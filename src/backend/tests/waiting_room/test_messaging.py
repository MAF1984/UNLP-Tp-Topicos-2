"""Consumidores del Waiting Room con RabbitMQ real: proyección de Catalog, liberación por órdenes, idempotencia y DLQ."""

import asyncio
import dataclasses
import json
import os
import time
import uuid

import aio_pika
import aiormq
import pytest
import pytest_asyncio
from waiting_room.fakes import FakeClock, FakeTokenSigner, InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.event_handlers import CatalogEventsHandler, OrderEventsHandler
from waiting_room_app.application.retry_policy import RetryPolicy
from waiting_room_app.domain.models import EventInfo
from waiting_room_app.domain.policy import WaitingRoomSettings
from waiting_room_app.infrastructure.messaging.rabbitmq_consumer import RabbitMQConsumer
from waiting_room_app.infrastructure.messaging.rabbitmq_topology import (
    CATALOG_EVENTS_SPEC,
    TICKETING_EVENTS_SPEC,
    declare_topology,
    dlq_name,
    wait_queue_name,
)

pytestmark = pytest.mark.integration


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST)")
    return f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/"


def envelope(event_type: str, payload: dict, *, occurred_at: str = "2027-01-01T10:00:00+00:00") -> dict:
    return {"message_id": str(uuid.uuid4()), "type": event_type, "version": 1, "occurred_at": occurred_at, "payload": payload}


@pytest_asyncio.fixture
async def bus():
    """Exchange y colas aislados por test, con los handlers reales sobre dobles en memoria."""
    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    catalog_spec = dataclasses.replace(CATALOG_EVENTS_SPEC, queue=f"{prefix}.{CATALOG_EVENTS_SPEC.queue}", base_delay_s=0.05)
    order_spec = dataclasses.replace(TICKETING_EVENTS_SPEC, queue=f"{prefix}.{TICKETING_EVENTS_SPEC.queue}", base_delay_s=0.05)
    topology = await declare_topology(channel, f"{prefix}.events", [catalog_spec, order_spec])
    exchange = await channel.get_exchange(f"{prefix}.events")

    clock, store, directory = FakeClock(), InMemoryQueueStore(), InMemoryEventDirectory()
    controller = AdmissionController(
        store=store, directory=directory, signer=FakeTokenSigner(), clock=clock, settings=WaitingRoomSettings(max_active=2)
    )
    catalog_handler, order_handler = CatalogEventsHandler(directory), OrderEventsHandler(store)
    calls = {"orders": 0}

    async def on_catalog(message: dict) -> None:
        await catalog_handler.handle(message)

    async def on_order(message: dict) -> None:
        calls["orders"] += 1
        await order_handler.handle(message)

    consumers = [
        RabbitMQConsumer(channel, catalog_spec, on_catalog, RetryPolicy(base_delay_s=0.05)),
        RabbitMQConsumer(channel, order_spec, on_order, RetryPolicy(base_delay_s=0.05)),
    ]
    for consumer in consumers:
        await consumer.start()

    async def publish(message: dict) -> None:
        await exchange.publish(
            aio_pika.Message(body=json.dumps(message).encode(), message_id=message["message_id"],
                             delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=message["type"], mandatory=True,
        )

    yield dict(publish=publish, store=store, directory=directory, controller=controller, clock=clock, calls=calls,
               channel=channel, specs=(catalog_spec, order_spec), topology=topology, exchange=exchange)
    for consumer in consumers:
        await consumer.stop()
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(f"{prefix}.events")
    await connection.close()


async def eventually(check, timeout_s: float = 5.0):
    started = time.monotonic()
    while time.monotonic() - started < timeout_s:
        result = await check()
        if result:
            return result
        await asyncio.sleep(0.05)
    raise AssertionError(f"no se cumplió en {timeout_s} s")


@pytest.mark.asyncio
async def test_se_declaran_las_colas_con_sus_esperas_y_dlq_y_los_bindings_correctos(bus):
    catalog_spec, order_spec = bus["specs"]

    assert CATALOG_EVENTS_SPEC.queue == "waiting-room.catalog-events" and CATALOG_EVENTS_SPEC.bindings == ["catalog.event.#"]
    assert set(TICKETING_EVENTS_SPEC.bindings) == {"ticketing.order.paid.v1", "ticketing.order.failed.v1"}
    for spec in (catalog_spec, order_spec):
        names = set(bus["topology"].queues[spec.queue])
        assert names == {spec.queue, *(wait_queue_name(spec.queue, n) for n in range(1, 5)), dlq_name(spec.queue)}


@pytest.mark.asyncio
async def test_published_y_updated_de_catalog_proyectan_requires_queue(bus):
    event_id = str(uuid.uuid4())
    await bus["publish"](envelope("catalog.event.published.v1", {"event_id": event_id, "status": "PUBLISHED", "requires_queue": True}))

    async def projected():
        info = await bus["directory"].get(event_id)
        return info is not None and info.requires_queue

    await eventually(projected)
    await bus["publish"](envelope("catalog.event.updated.v1", {"event_id": event_id, "status": "PUBLISHED", "requires_queue": False},
                                  occurred_at="2027-01-01T11:00:00+00:00"))

    async def switched_off():
        return not (await bus["directory"].get(event_id)).requires_queue

    await eventually(switched_off)


@pytest.mark.asyncio
async def test_las_capacity_changed_de_catalog_no_se_enrutan_a_la_sala(bus):
    # `catalog.event.#` no matchea `catalog.section.…`: sin binding, el publisher con `mandatory` recibe NO_ROUTE
    with pytest.raises(aiormq.exceptions.PublishError):
        await bus["exchange"].publish(
            aio_pika.Message(body=b"{}"), routing_key="catalog.section.capacity_changed.v1", mandatory=True
        )

    assert bus["directory"].events == {}


@pytest.mark.asyncio
async def test_order_paid_libera_el_cupo_y_la_entrega_triple_no_libera_de_mas(bus):
    event_id = str(uuid.uuid4())
    for user in ("a", "b", "c"):
        await bus["store"].join(event_id, user, bus["clock"].now_ms())
    bus["clock"].advance(1)
    for user in ("a", "b", "c"):
        bus["store"].seen[event_id][user] = bus["clock"].now_ms()
    await bus["directory"].upsert(EventInfo(event_id, True, "PUBLISHED", 1))
    await bus["controller"].run_once()
    assert sorted(bus["store"].active[event_id]) == ["a", "b"]

    paid = envelope("ticketing.order.paid.v1", {"user_id": "a", "event_id": event_id})
    for _ in range(3):
        await bus["publish"](paid)

    async def released():
        return bus["calls"]["orders"] == 3 and "a" not in bus["store"].active[event_id]

    await eventually(released)
    assert sorted(bus["store"].active[event_id]) == ["b"]  # una sola liberación, aunque se entregó tres veces


@pytest.mark.asyncio
async def test_un_mensaje_que_siempre_falla_pasa_por_las_esperas_y_termina_en_la_dlq_con_x_attempt_5(bus, caplog):
    _, order_spec = bus["specs"]
    spec = dataclasses.replace(order_spec, queue=f"{order_spec.queue}-x")
    await declare_topology(bus["channel"], bus["exchange"].name, [spec])

    async def always_fails(_: dict) -> None:
        raise RuntimeError("falla")

    failing = RabbitMQConsumer(bus["channel"], spec, always_fails, RetryPolicy(base_delay_s=0.02))
    await failing.start()
    await bus["publish"](envelope("ticketing.order.paid.v1", {"user_id": "z", "event_id": "e"}))
    dlq = await bus["channel"].declare_queue(dlq_name(spec.queue), passive=True)

    async def dead_lettered():
        return await dlq.get(fail=False)

    with caplog.at_level("ERROR", logger="waiting_room.consumer"):
        message = await eventually(dead_lettered, timeout_s=8)
    assert int(message.headers["x-attempt"]) == 5 and "ALERTA DLQ" in caplog.text
    await message.ack()
    await failing.stop()
    for name in (spec.queue, *(wait_queue_name(spec.queue, n) for n in range(1, 5)), dlq_name(spec.queue)):
        await bus["channel"].queue_delete(name)

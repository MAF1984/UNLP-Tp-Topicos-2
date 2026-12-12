"""Consumo de eventos de Catalog con PostgreSQL y RabbitMQ reales (specs ticketing-catalog-sync): idempotencia,
reintento de capacity_changed adelantado y DLQ ante un payload inválido."""

import asyncio
import dataclasses
import json
import logging
import os
import uuid

import aio_pika
import pytest
import pytest_asyncio

from tests.shared.catalog_event_samples import GENERAL_SECTION_ID, envelope_for
from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import scalar

PUBLISHED = "catalog.event.published.v1"
CAPACITY = "catalog.section.capacity_changed.v1"
T = {"early": "2026-12-01T12:00:00+00:00", "late": "2026-12-01T12:05:00+00:00"}


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST); se ejecuta en el contenedor de Compose")
    return (f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
            f"@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/")


@pytest_asyncio.fixture
async def consuming(engine, clock):
    """Consumidor real de Catalog sobre una topología aislada, con esperas de 50 ms."""
    from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
    from ticketing_app.application.event_consumer import RetryPolicy
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork
    from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
    from ticketing_app.infrastructure.adapters.rabbitmq_topology import TICKETING_CONSUMERS, declare_topology

    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    (base,) = [s for s in TICKETING_CONSUMERS if s.queue == "ticketing.catalog-events"]
    spec = dataclasses.replace(base, queue=f"{prefix}.catalog-events", base_delay_s=0.05)
    exchange_name = f"{prefix}.events"
    topology = await declare_topology(channel, exchange_name, [spec])
    consumer = RabbitMQConsumer(
        channel, spec, spec.inbox, lambda: PostgresUnitOfWork(engine, clock), CatalogEventsHandler().handle,
        RetryPolicy(base_delay_s=0.05),
    )
    await consumer.start()
    exchange = await channel.get_exchange(exchange_name)

    async def publish(envelope: dict) -> None:
        await exchange.publish(
            aio_pika.Message(body=json.dumps(envelope).encode(), message_id=envelope["message_id"],
                             content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=envelope["type"], mandatory=True,
        )

    yield {"publish": publish, "channel": channel, "spec": spec}
    await consumer.stop()
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(exchange_name)
    await connection.close()


async def wait_until(check, timeout_s=10.0):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if await check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("se agotó la espera")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_published_entregado_tres_veces_produce_un_solo_efecto(consuming, engine):
    """
    GIVEN un published con un message_id dado
    WHEN el broker lo entrega 3 veces
    THEN hay una fila de event_sale, 2 de inventory_section, 3 de seat y una de inbox, y se puede reservar un asiento
    """
    envelope = envelope_for(PUBLISHED)
    for _ in range(3):
        await consuming["publish"](envelope)

    async def settled():
        return await scalar(engine, "SELECT count(*) FROM event_sale") == 1
    await wait_until(settled)
    await asyncio.sleep(0.3)  # deja pasar las otras dos entregas

    assert await scalar(engine, "SELECT count(*) FROM event_sale") == 1
    assert await scalar(engine, "SELECT count(*) FROM inventory_section") == 2
    assert await scalar(engine, "SELECT count(*) FROM seat") == 3
    assert await scalar(engine, "SELECT count(*) FROM zone_inventory") == 1
    assert await scalar(engine, "SELECT count(*) FROM inbox WHERE message_id = :m", m=envelope["message_id"]) == 1
    assert await scalar(engine, "SELECT status FROM event_sale") == "ON_SALE"
    await assert_inventory_invariants(engine)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_capacity_changed_antes_de_published_se_reintenta_y_se_aplica(consuming, engine):
    """
    GIVEN un capacity_changed que llega antes que la publicación
    WHEN el consumidor falla de forma transitoria y la publicación llega después
    THEN el reintento con backoff aplica el ajuste y la zona queda con 650
    """
    await consuming["publish"](envelope_for(CAPACITY, occurred_at=T["late"]))
    await asyncio.sleep(0.2)  # al menos un intento fallido
    assert await scalar(engine, "SELECT count(*) FROM inbox") == 0

    await consuming["publish"](envelope_for(PUBLISHED, occurred_at=T["early"]))

    async def applied():
        return await scalar(engine, "SELECT capacity FROM zone_inventory WHERE zone_id = :z", z=GENERAL_SECTION_ID) == 650
    await wait_until(applied)
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=GENERAL_SECTION_ID) == 650
    await assert_inventory_invariants(engine)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_un_payload_invalido_llega_a_la_dlq_con_x_attempt_5_y_log_error(consuming, engine, caplog):
    """
    GIVEN un published sin la lista sections
    WHEN el consumidor lo intenta en los 5 intentos
    THEN termina en la DLQ con x-attempt = 5 y se registra un log ERROR; no deja inbox ni inventario
    """
    envelope = envelope_for(PUBLISHED)
    del envelope["payload"]["sections"]
    dlq_name = f"{consuming['spec'].queue}.dlq"
    dlq = await consuming["channel"].declare_queue(dlq_name, passive=True)

    with caplog.at_level(logging.ERROR, logger="ticketing.consumer"):
        await consuming["publish"](envelope)
        incoming = None
        for _ in range(300):  # get() no espera: se sondea la DLQ
            incoming = await dlq.get(fail=False)
            if incoming is not None:
                break
            await asyncio.sleep(0.05)
    assert incoming is not None, "el mensaje no llegó a la DLQ"
    await incoming.ack()

    assert int(incoming.headers["x-attempt"]) == 5
    assert "InvalidCatalogEvent" in incoming.headers["x-error"]
    assert any(r.levelno == logging.ERROR and envelope["message_id"] in r.getMessage() for r in caplog.records)
    assert await scalar(engine, "SELECT count(*) FROM inbox") == 0
    assert await scalar(engine, "SELECT count(*) FROM event_sale") == 0


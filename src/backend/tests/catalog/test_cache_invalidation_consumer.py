"""Cola `catalog.cache-invalidation` y su consumidor con reintento y DLQ, contra el RabbitMQ de Compose."""

import asyncio
import dataclasses
import json
import logging
import os
import uuid

import aio_pika
import pytest
import pytest_asyncio
from catalog_app.application.retry_policy import RetryPolicy
from catalog_app.infrastructure.messaging.rabbitmq_consumer import RabbitMQConsumer
from catalog_app.infrastructure.messaging.rabbitmq_topology import (
    CACHE_INVALIDATION_SPEC,
    declare_topology,
    dlq_name,
    wait_queue_name,
)

from tests.shared.catalog_event_contract import CATALOG_EVENT_TYPES
from tests.shared.catalog_event_samples import envelope_for


def test_la_cola_de_invalidacion_esta_declarada_con_sus_bindings():
    spec = CACHE_INVALIDATION_SPEC
    assert spec.queue == "catalog.cache-invalidation"
    assert spec.bindings == ["catalog.event.#", "catalog.section.#"]
    assert (spec.base_delay_s, spec.max_attempts) == (1.0, 5)
    assert [wait_queue_name(spec.queue, n) for n in (1, 4)] == [f"{spec.queue}.wait.1", f"{spec.queue}.wait.4"]
    assert dlq_name(spec.queue) == "catalog.cache-invalidation.dlq"


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST); se ejecuta en el contenedor de Compose")
    return (f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
            f"@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/")


@pytest_asyncio.fixture
async def broker():
    """Topología real con nombres aislados por test, para no tocar las colas del entorno de desarrollo."""
    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    spec = dataclasses.replace(CACHE_INVALIDATION_SPEC, queue=f"{prefix}.cache-invalidation", base_delay_s=0.05)
    exchange_name = f"{prefix}.events"
    topology = await declare_topology(channel, exchange_name, [spec])
    exchange = await channel.get_exchange(exchange_name)

    async def publish(envelope: dict) -> None:
        await exchange.publish(
            aio_pika.Message(body=json.dumps(envelope).encode(), message_id=envelope["message_id"],
                             content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=envelope["type"], mandatory=True,
        )

    yield {"channel": channel, "spec": spec, "topology": topology, "publish": publish}
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(exchange_name)
    await connection.close()


async def wait_until(check, timeout_s=10.0):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("se agotó la espera")


pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_se_declaran_la_cola_las_esperas_y_la_dlq(broker):
    queue = broker["spec"].queue
    assert set(broker["topology"].all_queue_names()) == {
        queue, *(f"{queue}.wait.{n}" for n in range(1, 5)), f"{queue}.dlq"}
    for name in broker["topology"].all_queue_names():
        await broker["channel"].declare_queue(name, passive=True)


@pytest.mark.asyncio
async def test_la_topologia_es_idempotente(broker):
    again = await declare_topology(broker["channel"], f"{broker['spec'].queue.split('.cache')[0]}.events",
                                   [broker["spec"]])
    assert set(again.all_queue_names()) == set(broker["topology"].all_queue_names())


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", CATALOG_EVENT_TYPES)
async def test_cada_evento_de_catalog_llega_a_la_cola_principal_incluido_capacity_changed(broker, event_type):
    await broker["publish"](envelope_for(event_type))  # mandatory=True: falla si ninguna cola lo recibe
    queue = await broker["channel"].declare_queue(broker["spec"].queue, passive=True)
    incoming = await queue.get(timeout=5)
    await incoming.ack()
    assert incoming.routing_key == event_type


@pytest.mark.asyncio
async def test_un_mensaje_procesado_se_confirma_y_la_cola_queda_vacia(broker):
    seen = []

    async def handler(envelope):
        seen.append(envelope["type"])

    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], handler, RetryPolicy(base_delay_s=0.05))
    await consumer.start()
    await broker["publish"](envelope_for("catalog.event.updated.v1"))
    await wait_until(lambda: seen)
    await consumer.stop()

    queue = await broker["channel"].declare_queue(broker["spec"].queue, passive=True)
    assert seen == ["catalog.event.updated.v1"] and queue.declaration_result.message_count == 0


@pytest.mark.asyncio
async def test_si_el_handler_falla_el_mensaje_pasa_a_una_espera_y_se_reintenta(broker):
    attempts = []

    async def flaky(envelope):
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("caché caída")

    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], flaky, RetryPolicy(base_delay_s=0.05))
    await consumer.start()
    await broker["publish"](envelope_for("catalog.event.cancelled.v1"))
    await wait_until(lambda: len(attempts) == 3)
    await consumer.stop()

    dlq = await broker["channel"].declare_queue(dlq_name(broker["spec"].queue), passive=True)
    assert dlq.declaration_result.message_count == 0  # el tercer intento tuvo éxito: nada llegó a la DLQ


@pytest.mark.asyncio
async def test_un_payload_invalido_llega_a_la_dlq_con_x_attempt_5_y_log_error(broker, caplog):
    from catalog.fakes_cache import InMemoryCache
    from catalog_app.application.cache_invalidation import CacheInvalidationHandler

    handler = CacheInvalidationHandler(InMemoryCache())
    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], handler.handle, RetryPolicy(base_delay_s=0.05))
    envelope = envelope_for("catalog.event.updated.v1")
    del envelope["payload"]["event_id"]
    dlq = await broker["channel"].declare_queue(dlq_name(broker["spec"].queue), passive=True)

    await consumer.start()
    with caplog.at_level(logging.ERROR, logger="catalog.consumer"):
        await broker["publish"](envelope)
        incoming = None
        for _ in range(300):
            incoming = await dlq.get(fail=False)
            if incoming is not None:
                break
            await asyncio.sleep(0.05)
    await consumer.stop()

    assert incoming is not None, "el mensaje no llegó a la DLQ"
    await incoming.ack()
    assert int(incoming.headers["x-attempt"]) == 5 and "InvalidCacheEvent" in incoming.headers["x-error"]
    assert any(r.levelno == logging.ERROR and envelope["message_id"] in r.getMessage() for r in caplog.records)

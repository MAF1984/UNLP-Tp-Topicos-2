"""Relay de Catalog contra el RabbitMQ real: publisher confirms, `mandatory=True` y no ruteables (design D14)."""

import json
import os
import uuid

import pytest
import pytest_asyncio
from catalog.test_outbox_relay_pg import _add, _scalar
from catalog_app.application.outbox_relay import OutboxRelay
from catalog_app.infrastructure.db.relay import PostgresRelayUnitOfWork

CAPACITY = "catalog.section.capacity_changed.v1"


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST); se ejecuta en el contenedor de Compose")
    return (
        f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
        f"@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/"
    )


@pytest_asyncio.fixture
async def broker():
    import aio_pika
    from catalog_app.infrastructure.messaging.rabbitmq_topology import declare_exchange

    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    exchange_name = f"test.{uuid.uuid4().hex[:8]}.events"
    await declare_exchange(channel, exchange_name)
    yield {"channel": channel, "exchange": exchange_name}
    await channel.exchange_delete(exchange_name)
    await connection.close()


async def _bind_queue(broker, pattern="catalog.event.#"):
    queue = await broker["channel"].declare_queue(exclusive=True, auto_delete=True)
    await queue.bind(broker["exchange"], routing_key=pattern)
    return queue


def _relay(session_factory, broker):
    from catalog_app.infrastructure.messaging.rabbitmq_publisher import RabbitMQPublisher

    return OutboxRelay(
        lambda: PostgresRelayUnitOfWork(session_factory), RabbitMQPublisher(broker["channel"], broker["exchange"])
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_declare_exchange_es_idempotente(broker):
    from catalog_app.infrastructure.messaging.rabbitmq_topology import declare_exchange

    await declare_exchange(broker["channel"], broker["exchange"])
    await declare_exchange(broker["channel"], broker["exchange"])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_el_mensaje_llega_a_una_cola_enlazada_con_envelope_y_headers(session_factory, broker):
    queue = await _bind_queue(broker, "catalog.section.#")
    (row_id,) = await _add(session_factory, 1, trace_id="trace-abc")

    assert await _relay(session_factory, broker).run_once() == 1

    incoming = await queue.get(timeout=5)
    await incoming.ack()
    body = json.loads(incoming.body)
    assert body["message_id"] == row_id and body["type"] == CAPACITY and body["version"] == 1
    assert body["trace_id"] == "trace-abc"
    assert incoming.routing_key == CAPACITY
    assert incoming.delivery_mode == 2  # persistente
    assert incoming.headers["x-trace-id"] == "trace-abc"
    assert await _scalar(session_factory, "SELECT published_at IS NOT NULL FROM catalog.outbox WHERE id = :i", i=row_id)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_sin_cola_enlazada_queda_pendiente_unroutable_y_luego_se_publica(session_factory, broker):
    (row_id,) = await _add(session_factory, 1)
    relay = _relay(session_factory, broker)

    # (b) ninguna cola enlazada: el broker devuelve el mensaje y la fila no se marca
    assert await relay.run_once() == 0
    assert await _scalar(session_factory, "SELECT published_at IS NULL FROM catalog.outbox WHERE id = :i", i=row_id)
    assert await _scalar(session_factory, "SELECT attempts FROM catalog.outbox WHERE id = :i", i=row_id) == 1
    assert "UNROUTABLE" in await _scalar(
        session_factory, "SELECT last_error FROM catalog.outbox WHERE id = :i", i=row_id
    )

    # (c) aparece la cola: la siguiente corrida publica y marca la fila
    queue = await _bind_queue(broker, "catalog.section.#")
    assert await relay.run_once() == 1
    incoming = await queue.get(timeout=5)
    await incoming.ack()
    assert json.loads(incoming.body)["message_id"] == row_id
    assert await _scalar(session_factory, "SELECT published_at IS NOT NULL FROM catalog.outbox WHERE id = :i", i=row_id)

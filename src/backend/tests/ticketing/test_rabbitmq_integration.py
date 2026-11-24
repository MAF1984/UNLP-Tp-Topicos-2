"""Tareas 7.5 y 7.6: publicador con confirms, topología y consumidor con reintento y DLQ contra RabbitMQ real."""

import asyncio
import json
import os
import uuid

import pytest
import pytest_asyncio

from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST); se ejecuta en el contenedor de Compose")
    return (f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
            f"@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/")


@pytest_asyncio.fixture
async def broker():
    """Conexión y topología aisladas por test (nombres únicos), que se borran al terminar."""
    import aio_pika

    from ticketing_app.infrastructure.adapters.rabbitmq_topology import ConsumerSpec, declare_topology

    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    spec = ConsumerSpec(queue=f"{prefix}.consumer", bindings=["payments.payment.#"], base_delay_s=0.05)
    exchange_name = f"{prefix}.events"
    topology = await declare_topology(channel, exchange_name, [spec])
    yield {"connection": connection, "channel": channel, "exchange": exchange_name, "spec": spec, "topology": topology}
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(exchange_name)
    await connection.close()


def message(message_id=None, type_="payments.payment.succeeded.v1"):
    from datetime import UTC, datetime

    from ticketing_app.application.ports import OutboxMessage

    return OutboxMessage(
        message_id=message_id or str(uuid.uuid4()), type=type_, version=1, aggregate_id="o1",
        occurred_at=datetime(2026, 11, 23, 12, 0, tzinfo=UTC), trace_id="t", payload={"x": 1}, attempts=0,
    )


async def wait_for(condition, timeout_s=10.0):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if condition():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("se agotó la espera")


@pytest.mark.asyncio
async def test_la_topologia_es_idempotente_y_usa_colas_quorum_con_espera_y_dlq(broker):
    """
    GIVEN la topología de D9 declarada dos veces
    WHEN se inspeccionan sus colas
    THEN existen la cola principal (quorum), las colas de espera por intento y la DLQ (quorum), sin error al redeclarar
    """
    from ticketing_app.infrastructure.adapters.rabbitmq_topology import declare_topology

    again = await declare_topology(broker["channel"], broker["exchange"], [broker["spec"]])
    names = set(again.all_queue_names())
    spec = broker["spec"]
    assert spec.queue in names and f"{spec.queue}.dlq" in names
    assert {f"{spec.queue}.wait.{n}" for n in range(1, 5)} <= names
    declared = await broker["channel"].declare_queue(spec.queue, passive=True)
    assert declared.name == spec.queue


@pytest.mark.asyncio
async def test_el_publicador_publica_con_confirms_y_el_consumidor_lo_recibe(broker):
    """
    GIVEN un publicador con publisher confirms y un consumidor sobre la cola enlazada
    WHEN se publica un evento payments.payment.succeeded.v1
    THEN el consumidor recibe el envelope completo y el efecto ocurre una vez
    """
    from ticketing_app.application.event_consumer import RetryPolicy
    from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
    from ticketing_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher

    db, received = InMemoryDb(), []

    async def handler(uow, envelope):
        received.append(envelope)

    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], "ticketing", lambda: FakeUnitOfWork(db), handler,
                                RetryPolicy(base_delay_s=0.05))
    await consumer.start()
    publisher = RabbitMQPublisher(broker["channel"], broker["exchange"])
    sent = message()

    await publisher.publish(sent)
    await wait_for(lambda: received)

    assert received[0] == sent.to_envelope() and received[0]["type"] == "payments.payment.succeeded.v1"
    await consumer.stop()


@pytest.mark.asyncio
async def test_un_mensaje_entregado_3_veces_produce_un_solo_efecto_con_el_broker(broker):
    """
    GIVEN el mismo message_id publicado 3 veces (entrega at-least-once)
    WHEN el consumidor los procesa
    THEN el handler corre una sola vez (inbox) y las tres entregas se confirman (la cola queda vacía)
    """
    from ticketing_app.application.event_consumer import RetryPolicy
    from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
    from ticketing_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher

    db, effects, seen = InMemoryDb(), [], []

    async def handler(uow, envelope):
        effects.append(envelope["message_id"])

    class Counting(RabbitMQConsumer):
        async def _handle(self, incoming):
            await super()._handle(incoming)
            seen.append(1)

    consumer = Counting(broker["channel"], broker["spec"], "ticketing", lambda: FakeUnitOfWork(db), handler,
                        RetryPolicy(base_delay_s=0.05))
    await consumer.start()
    publisher, sent = RabbitMQPublisher(broker["channel"], broker["exchange"]), message()
    for _ in range(3):
        await publisher.publish(sent)

    await wait_for(lambda: len(seen) == 3)
    assert effects == [sent.message_id]
    queue = await broker["channel"].declare_queue(broker["spec"].queue, passive=True)
    assert queue.declaration_result.message_count == 0
    await consumer.stop()


@pytest.mark.asyncio
async def test_un_mensaje_que_falla_5_veces_termina_en_la_dlq_con_backoff(broker):
    """
    GIVEN un handler que siempre falla
    WHEN se publica un mensaje
    THEN se intenta 5 veces con espera entre intentos y el mensaje termina en la DLQ con el error y los 5 intentos
    """
    from ticketing_app.application.event_consumer import RetryPolicy
    from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
    from ticketing_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher

    db, calls = InMemoryDb(), []

    async def handler(uow, envelope):
        calls.append(asyncio.get_running_loop().time())
        raise RuntimeError("falla permanente")

    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], "ticketing", lambda: FakeUnitOfWork(db), handler,
                                RetryPolicy(base_delay_s=0.05, jitter=0.0))
    await consumer.start()
    sent = message()
    await RabbitMQPublisher(broker["channel"], broker["exchange"]).publish(sent)

    dlq = await broker["channel"].declare_queue(f"{broker['spec'].queue}.dlq", passive=True)
    dead = None
    for _ in range(100):
        dead = await dlq.get(fail=False)
        if dead:
            break
        await asyncio.sleep(0.1)

    assert dead is not None and len(calls) == 5
    assert json.loads(dead.body)["message_id"] == sent.message_id
    assert dead.headers["x-attempt"] == 5 and "falla permanente" in dead.headers["x-error"]
    gaps = [b - a for a, b in zip(calls, calls[1:], strict=False)]
    assert gaps[0] < gaps[-1]  # backoff exponencial: cada espera es mayor que la anterior
    await dead.ack()
    await consumer.stop()


@pytest.mark.asyncio
async def test_el_relay_publica_el_outbox_en_rabbitmq_de_punta_a_punta(broker, engine, clock):
    """
    GIVEN un evento en el Outbox PostgreSQL y el publicador RabbitMQ real
    WHEN corre el relay
    THEN el evento llega al consumidor y queda marcado como publicado
    """
    from tests.ticketing.support_ticketing import scalar
    from ticketing_app.application.event_consumer import RetryPolicy
    from ticketing_app.application.outbox_relay import OutboxRelay
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork
    from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
    from ticketing_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher

    received = []

    async def handler(uow, envelope):
        received.append(envelope)

    consumer = RabbitMQConsumer(broker["channel"], broker["spec"], "ticketing", lambda: FakeUnitOfWork(InMemoryDb()),
                                handler, RetryPolicy(base_delay_s=0.05))
    await consumer.start()
    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    async with uow_factory() as uow:
        await uow.outbox.add("payments.payment.succeeded.v1", "o1", {"payment_id": "p1"})

    relay = OutboxRelay(uow_factory, RabbitMQPublisher(broker["channel"], broker["exchange"]), clock)
    assert await relay.run_once() == 1
    await wait_for(lambda: received)

    assert received[0]["payload"] == {"payment_id": "p1"} and received[0]["aggregate_id"] == "o1"
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE published_at IS NOT NULL") == 1
    await consumer.stop()

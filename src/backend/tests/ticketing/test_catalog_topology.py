"""Topología y consumo de los eventos de Catalog en Ticketing (design D6, D14): cola, esperas, DLQ y bindings."""

import asyncio
import dataclasses
import json
import os
import uuid

import pytest
import pytest_asyncio

from tests.shared.catalog_event_contract import CATALOG_EVENT_TYPES
from tests.shared.catalog_event_samples import ALL_SAMPLES, envelope_for
from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb

CAPACITY = "catalog.section.capacity_changed.v1"


def catalog_spec():
    from ticketing_app.infrastructure.adapters.rabbitmq_topology import TICKETING_CONSUMERS

    (spec,) = [s for s in TICKETING_CONSUMERS if s.queue == "ticketing.catalog-events"]
    return spec


def topic_matches(pattern: str, routing_key: str) -> bool:
    """Semántica de los topic exchanges de AMQP por palabras: `*` = una palabra, `#` = cero o más."""

    def match(p: list[str], k: list[str]) -> bool:
        if not p:
            return not k
        if p[0] == "#":
            return any(match(p[1:], k[i:]) for i in range(len(k) + 1))
        return bool(k) and p[0] in ("*", k[0]) and match(p[1:], k[1:])

    return match(pattern.split("."), routing_key.split("."))


def test_la_cola_de_catalog_esta_declarada_con_sus_bindings():
    spec = catalog_spec()
    assert spec.bindings == ["catalog.event.#", "catalog.section.#"]
    assert (spec.base_delay_s, spec.max_attempts) == (1.0, 5)


@pytest.mark.parametrize("event_type", CATALOG_EVENT_TYPES)
def test_cada_tipo_de_evento_de_catalog_tiene_un_binding(event_type):
    """
    GIVEN los cuatro tipos de evento del contrato de Catalog
    WHEN se comparan con los bindings de ticketing.catalog-events
    THEN todos matchean al menos uno (un tipo nuevo sin binding bloquearía el outbox de Catalog, D14)
    """
    assert any(topic_matches(p, event_type) for p in catalog_spec().bindings), f"{event_type} sin binding"


def test_el_matcheo_de_topics_distingue_un_tipo_sin_binding():
    assert topic_matches("catalog.event.#", "catalog.event.published.v1")
    assert topic_matches("catalog.section.#", CAPACITY)
    assert not topic_matches("catalog.event.#", CAPACITY)
    assert not any(topic_matches(p, "catalog.venue.created.v1") for p in catalog_spec().bindings)


def amqp_url() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST); se ejecuta en el contenedor de Compose")
    return (f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
            f"@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/")


@pytest_asyncio.fixture
async def broker():
    """Topología real de Catalog con nombres aislados por test, sin tocar las colas del entorno de desarrollo."""
    import aio_pika

    from ticketing_app.infrastructure.adapters.rabbitmq_topology import declare_topology

    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    spec = dataclasses.replace(catalog_spec(), queue=f"{prefix}.catalog-events", base_delay_s=0.05)
    exchange_name = f"{prefix}.events"
    topology = await declare_topology(channel, exchange_name, [spec])
    yield {"connection": connection, "channel": channel, "exchange": exchange_name, "spec": spec,
           "topology": topology}
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(exchange_name)
    await connection.close()


@pytest.mark.asyncio
async def test_se_declaran_la_cola_las_esperas_y_la_dlq(broker):
    """
    GIVEN la topología de ticketing.catalog-events declarada
    WHEN se inspeccionan sus colas
    THEN existen la principal, .wait.1 a .wait.4 y la .dlq
    """
    queue = broker["spec"].queue
    names = set(broker["topology"].all_queue_names())
    assert names == {queue, *(f"{queue}.wait.{n}" for n in range(1, 5)), f"{queue}.dlq"}
    for name in names:
        await broker["channel"].declare_queue(name, passive=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", CATALOG_EVENT_TYPES)
async def test_cada_evento_de_catalog_llega_a_la_cola_principal(broker, event_type):
    """
    GIVEN la cola enlazada con catalog.event.# y catalog.section.#
    WHEN se publica con mandatory=True cada tipo de evento de Catalog
    THEN el broker lo rutea (no lo devuelve) y llega a la cola principal, incluido capacity_changed
    """
    import aio_pika

    exchange = await broker["channel"].get_exchange(broker["exchange"])
    await exchange.publish(
        aio_pika.Message(body=json.dumps(envelope_for(event_type)).encode()), routing_key=event_type, mandatory=True
    )
    queue = await broker["channel"].declare_queue(broker["spec"].queue, passive=True)
    incoming = await queue.get(timeout=5)
    await incoming.ack()
    assert incoming.routing_key == event_type


def test_los_ejemplos_compartidos_cubren_todos_los_tipos():
    assert set(ALL_SAMPLES) == set(CATALOG_EVENT_TYPES)


@pytest.mark.asyncio
async def test_background_tasks_arranca_un_consumidor_por_spec(broker, monkeypatch):
    """
    GIVEN BackgroundTasks con los handlers de Payments y de Catalog
    WHEN el broker entrega un capacity_changed a la cola de Catalog
    THEN lo procesa el CatalogEventsHandler con el inbox `ticketing.catalog-events`
    """
    from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
    from ticketing_app.infrastructure import background
    from ticketing_app.infrastructure.adapters import rabbitmq_topology

    monkeypatch.setenv("EVENTS_EXCHANGE", broker["exchange"])
    monkeypatch.setattr(background, "amqp_url", amqp_url)
    monkeypatch.setattr(background, "TICKETING_CONSUMERS", [broker["spec"]])
    monkeypatch.setattr(rabbitmq_topology, "TICKETING_CONSUMERS", [broker["spec"]])

    class Idle:
        async def run_forever(self, stop, interval=1.0):
            await stop.wait()

    class PaymentsStub:
        handle = None

    db, seen = InMemoryDb(), []

    class RecordingCatalogHandler(CatalogEventsHandler):
        async def handle(self, uow, envelope):
            seen.append(envelope["type"])

    class Clock:
        def now(self):
            raise AssertionError("no se usa")

    tasks = background.BackgroundTasks(
        lambda: FakeUnitOfWork(db), Clock(), Idle(), Idle(), PaymentsStub(), RecordingCatalogHandler()
    )
    tasks.start()
    try:
        exchange = await broker["channel"].get_exchange(broker["exchange"])
        import aio_pika

        for _ in range(100):  # el supervisor declara la topología y consume al conectar
            try:
                await exchange.publish(
                    aio_pika.Message(body=json.dumps(envelope_for(CAPACITY)).encode()),
                    routing_key=CAPACITY, mandatory=True,
                )
                break
            except Exception:  # noqa: BLE001 - todavía no hay cola enlazada
                await asyncio.sleep(0.05)
        for _ in range(100):
            if seen:
                break
            await asyncio.sleep(0.05)
    finally:
        await tasks.stop()
    assert seen == [CAPACITY]
    assert any(consumer == "ticketing.catalog-events" for _, consumer in db.inbox)

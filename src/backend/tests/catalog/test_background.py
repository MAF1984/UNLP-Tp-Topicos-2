"""Tareas de fondo de Catalog (spec catalog-event-relay: degradación controlada y relay desactivado)."""

import asyncio

import pytest
from catalog.fakes import FakeRelayStore, FakeRelayUnitOfWork
from catalog.test_catalog_api import build_test_catalog_app
from catalog.test_rabbitmq_relay_integration import amqp_url
from httpx import ASGITransport, AsyncClient

from tests.shared.catalog_event_samples import ALL_SAMPLES

CAPACITY = "catalog.section.capacity_changed.v1"


def _connect_spy(monkeypatch):
    import aio_pika

    calls = []

    async def spy(*args, **kwargs):
        calls.append(args)
        raise AssertionError("no debe abrir conexión con RabbitMQ")

    monkeypatch.setattr(aio_pika, "connect_robust", spy)
    return calls


@pytest.mark.asyncio
async def test_sin_flag_no_hay_conexion_al_broker(monkeypatch):
    monkeypatch.delenv("CATALOG_BACKGROUND_ENABLED", raising=False)
    calls = _connect_spy(monkeypatch)
    app, *_ = build_test_catalog_app()

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.1)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            assert (await client.get("/health")).status_code == 200

    assert calls == []


@pytest.mark.asyncio
async def test_con_flag_distinto_de_true_no_hay_conexion(monkeypatch):
    monkeypatch.setenv("CATALOG_BACKGROUND_ENABLED", "false")
    calls = _connect_spy(monkeypatch)
    app, *_ = build_test_catalog_app()

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.1)

    assert calls == []


@pytest.mark.asyncio
async def test_con_el_broker_caido_la_app_responde_y_reintenta(monkeypatch):
    """El broker no atiende: /health sigue en 200 y la conexión se reintenta sin terminar el proceso."""
    from catalog_app.infrastructure import background

    monkeypatch.setenv("CATALOG_BACKGROUND_ENABLED", "true")
    attempts = []

    async def failing_connect(*args, **kwargs):
        attempts.append(1)
        raise ConnectionError("broker caído")

    monkeypatch.setattr(background.aio_pika, "connect_robust", failing_connect)
    monkeypatch.setattr(background, "RECONNECT_DELAY_S", 0.05)
    app, *_ = build_test_catalog_app()

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            await asyncio.sleep(0.3)
            assert (await client.get("/health")).status_code == 200
    assert len(attempts) >= 3


@pytest.mark.integration
@pytest.mark.asyncio
async def test_con_flag_publica_y_se_recupera_cuando_el_broker_vuelve(monkeypatch):
    """Primero el broker está inaccesible (puerto cerrado); luego vuelve y el relay publica lo pendiente en orden."""
    import aio_pika
    from catalog_app.infrastructure import background

    real_url = amqp_url()  # omite el test si no hay RabbitMQ
    exchange = "test.background.events"
    monkeypatch.setenv("CATALOG_BACKGROUND_ENABLED", "true")
    monkeypatch.setenv("EVENTS_EXCHANGE", exchange)
    monkeypatch.setenv("OUTBOX_RELAY_INTERVAL_S", "0.05")
    monkeypatch.setattr(background, "RECONNECT_DELAY_S", 0.1)
    monkeypatch.setattr(background, "amqp_url", lambda: "amqp://guest:guest@127.0.0.1:1/")  # broker caído

    store = FakeRelayStore()
    for _ in range(3):
        store.add(CAPACITY, ALL_SAMPLES[CAPACITY]())
    app, *_ = build_test_catalog_app()
    app.state.relay_uow_factory = lambda: FakeRelayUnitOfWork(store)

    connection = await aio_pika.connect_robust(real_url)
    channel = await connection.channel()
    queue = None
    try:
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0.4)
            assert all(r["published_at"] is None for r in store.rows)  # nada se pierde mientras el broker no está

            exchange_obj = await channel.declare_exchange(exchange, aio_pika.ExchangeType.TOPIC, durable=True)
            queue = await channel.declare_queue(exclusive=True, auto_delete=True)
            await queue.bind(exchange_obj, routing_key="catalog.section.#")
            monkeypatch.setattr(background, "amqp_url", lambda: real_url)  # el broker vuelve

            for _ in range(100):
                if all(r["published_at"] is not None for r in store.rows):
                    break
                await asyncio.sleep(0.1)
        assert [r["published_at"] is not None for r in store.rows] == [True, True, True]
        received = [(await queue.get(timeout=5)) for _ in range(3)]
        assert [m.message_id for m in received] == [str(r["id"]) for r in store.rows]
    finally:
        await channel.exchange_delete(exchange)
        await connection.close()

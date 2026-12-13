"""El consumidor de invalidación dentro de BackgroundTasks y la degradación con el broker caído (spec catalog-cache-invalidation)."""

import asyncio
import dataclasses
import json
import os
import uuid

import aio_pika
import pytest
from catalog.fakes import FakeRelayStore, FakeRelayUnitOfWork
from catalog.fakes_cache import InMemoryCache
from catalog.test_catalog_read_cache_api import Env, create_event
from catalog_app.application import cache_keys
from catalog_app.application.cache_invalidation import CacheInvalidationHandler
from catalog_app.infrastructure import background
from catalog_app.infrastructure.cache import factory
from catalog_app.infrastructure.cache.config import CacheSettings
from catalog_app.infrastructure.messaging.rabbitmq_topology import CACHE_INVALIDATION_SPEC

from tests.catalog.test_cache_invalidation_consumer import amqp_url
from tests.shared.catalog_event_samples import envelope_for


@pytest.mark.integration
@pytest.mark.asyncio
async def test_el_consumidor_arranca_con_background_tasks_e_invalida_la_cache(monkeypatch):
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    exchange = f"{prefix}.events"
    spec = dataclasses.replace(CACHE_INVALIDATION_SPEC, queue=f"{prefix}.cache-invalidation", base_delay_s=0.05)
    monkeypatch.setenv("EVENTS_EXCHANGE", exchange)
    monkeypatch.setenv("OUTBOX_RELAY_INTERVAL_S", "0.05")
    monkeypatch.setattr(background, "CACHE_INVALIDATION_SPEC", spec)
    monkeypatch.setattr(background, "amqp_url", amqp_url)
    cache = InMemoryCache()
    event_id = envelope_for("catalog.event.cancelled.v1")["payload"]["event_id"]
    await cache.set(cache_keys.event_detail_key(event_id), "detalle", ttl_s=60, grace_s=30)
    handler = CacheInvalidationHandler(cache)

    tasks = background.BackgroundTasks(lambda: FakeRelayUnitOfWork(FakeRelayStore()), invalidation_handler=handler)
    tasks.start()
    connection = await aio_pika.connect_robust(amqp_url())
    try:
        channel = await connection.channel()
        ex = None
        for _ in range(100):  # el supervisor declara la topología al conectar
            try:
                ex = await channel.get_exchange(exchange, ensure=True)
                await channel.declare_queue(spec.queue, passive=True)
                break
            except Exception:  # noqa: BLE001
                channel = await connection.channel()
                await asyncio.sleep(0.05)
        envelope = envelope_for("catalog.event.cancelled.v1")
        await ex.publish(aio_pika.Message(body=json.dumps(envelope).encode(), message_id=envelope["message_id"]),
                         routing_key=envelope["type"])
        for _ in range(100):
            if await cache.get(cache_keys.event_detail_key(event_id)) is None:
                break
            await asyncio.sleep(0.05)
    finally:
        await tasks.stop()
        cleanup = await connection.channel()
        for name in (spec.queue, f"{spec.queue}.dlq", *(f"{spec.queue}.wait.{n}" for n in range(1, 5))):
            await cleanup.queue_delete(name)
        await cleanup.exchange_delete(exchange)
        await connection.close()

    assert await cache.get(cache_keys.event_detail_key(event_id)) is None
    assert await cache.counter(cache_keys.seats_generation_key(event_id)) == 1


@pytest.mark.asyncio
async def test_sin_el_flag_de_cache_no_se_arranca_ningun_consumidor(monkeypatch):
    """CACHE_ENABLED=false: BackgroundTasks no recibe handler y el lifespan no abre conexión con el broker."""
    calls = []

    async def spy(*args, **kwargs):
        calls.append(args)
        raise AssertionError("no debe conectarse")

    monkeypatch.setenv("CATALOG_BACKGROUND_ENABLED", "false")
    monkeypatch.setattr(background.aio_pika, "connect_robust", spy)
    env = Env()
    factory.set_read_through(env.read_through, CacheSettings(enabled=False))
    try:
        async with env.app.router.lifespan_context(env.app):
            await asyncio.sleep(0.05)
    finally:
        factory.set_read_through(None)

    assert calls == []


@pytest.mark.asyncio
async def test_con_el_broker_caido_catalog_responde_y_los_valores_se_renuevan_por_ttl(monkeypatch):
    """Sin invalidación (broker caído) la desactualización queda acotada por el TTL: SWR y luego MISS."""
    monkeypatch.setenv("CATALOG_BACKGROUND_ENABLED", "true")
    attempts = []

    async def broker_down(*args, **kwargs):
        attempts.append(1)
        raise ConnectionError("broker caído")

    monkeypatch.setattr(background.aio_pika, "connect_robust", broker_down)
    monkeypatch.setattr(background, "RECONNECT_DELAY_S", 0.05)
    env = Env()
    env.app.state.relay_uow_factory = lambda: FakeRelayUnitOfWork(FakeRelayStore())
    factory.set_read_through(env.read_through, CacheSettings(enabled=True))
    try:
        async with env.app.router.lifespan_context(env.app):
            async with env.http() as client:
                event = await create_event(env, client, title="Rock Fest")
                path = f"/events/{event['id']}"
                assert (await client.get(path)).headers["X-Cache"] == "MISS"

                edit = await client.patch(path, json={"title": "Rock Fest 2027"}, headers=env.owner)
                assert edit.status_code == 200
                stale_view = await client.get(path)  # el evento no llegó: la caché sigue con el título viejo
                assert (stale_view.headers["X-Cache"], stale_view.json()["title"]) == ("HIT", "Rock Fest")

                env.cache.clock.advance(61)  # vence el TTL blando (sin jitter), dentro de la gracia
                served = await client.get(path)
                await env.read_through.drain()
                refreshed = await client.get(path)

                env.cache.clock.advance(61 + 30)  # y pasada la gracia desaparece sola
                await client.patch(path, json={"title": "Rock Fest 2028"}, headers=env.owner)
                after_grace = await client.get(path)
    finally:
        factory.set_read_through(None)

    assert (served.headers["X-Cache"], served.json()["title"]) == ("STALE", "Rock Fest")
    assert (refreshed.headers["X-Cache"], refreshed.json()["title"]) == ("HIT", "Rock Fest 2027")
    assert (after_grace.headers["X-Cache"], after_grace.json()["title"]) == ("MISS", "Rock Fest 2028")
    assert attempts  # el supervisor reintentó la conexión sin tumbar el servicio


def test_el_entorno_define_la_url_del_broker():
    assert os.getenv("RABBITMQ_HOST") is None or amqp_url().startswith("amqp://")

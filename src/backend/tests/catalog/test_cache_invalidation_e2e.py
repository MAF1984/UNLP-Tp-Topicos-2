"""Invalidación de punta a punta con PostgreSQL, RabbitMQ y redis-cache reales (specs catalog-cache-invalidation y
catalog-read-cache): el cambio se ve en menos de 5 s, el cancelado deja de verse y la entrega triple no invalida de más."""

import asyncio
import dataclasses
import json
import time
import uuid

import aio_pika
import pytest
import pytest_asyncio
from catalog.test_cache_invalidation_consumer import amqp_url
from catalog.test_catalog_postgres_integration import _catalog_svc_url
from catalog.test_catalog_read_cache_pg import _cache_url, _publish_event, cached_app  # noqa: F401 - fixture
from catalog_app.application.cache_invalidation import CacheInvalidationHandler
from catalog_app.application.retry_policy import RetryPolicy
from catalog_app.infrastructure.api.dependencies import get_read_through
from catalog_app.infrastructure.messaging.rabbitmq_consumer import RabbitMQConsumer
from catalog_app.infrastructure.messaging.rabbitmq_topology import CACHE_INVALIDATION_SPEC, declare_topology
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.shared.catalog_event_samples import envelope_for

pytestmark = pytest.mark.integration


async def sql(statement: str, **params) -> None:
    engine = create_async_engine(_catalog_svc_url())
    try:
        async with engine.begin() as conn:
            await conn.execute(text(statement), params)
    finally:
        await engine.dispose()


def message(event_type: str, event_id: str, section_id: str | None = None) -> dict:
    envelope = envelope_for(event_type)
    envelope["payload"]["event_id"] = event_id
    envelope["aggregate_id"] = event_id
    if section_id and "section_id" in envelope["payload"]:
        envelope["payload"]["section_id"] = section_id
    return envelope


@pytest_asyncio.fixture
async def bus(cached_app):  # noqa: F811
    """Consumidor real de invalidación sobre una topología aislada, con la caché del app bajo prueba."""
    read_through = cached_app.dependency_overrides[get_read_through]()
    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    spec = dataclasses.replace(CACHE_INVALIDATION_SPEC, queue=f"{prefix}.cache-invalidation", base_delay_s=0.05)
    topology = await declare_topology(channel, f"{prefix}.events", [spec])
    exchange = await channel.get_exchange(f"{prefix}.events")
    handler = CacheInvalidationHandler(read_through.cache)
    consumer = RabbitMQConsumer(channel, spec, handler.handle, RetryPolicy(base_delay_s=0.05))
    await consumer.start()

    async def publish(envelope: dict) -> None:
        await exchange.publish(
            aio_pika.Message(body=json.dumps(envelope).encode(), message_id=envelope["message_id"],
                             delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=envelope["type"], mandatory=True,
        )

    yield {"publish": publish, "read_through": read_through, "channel": channel, "spec": spec}
    await consumer.stop()
    for name in topology.all_queue_names():
        await channel.queue_delete(name)
    await channel.exchange_delete(f"{prefix}.events")
    await connection.close()


async def eventually(check, timeout_s=5.0):
    """Repite `check()` hasta que devuelva algo verdadero; falla si pasan más de `timeout_s` segundos."""
    started = time.monotonic()
    while time.monotonic() - started < timeout_s:
        result = await check()
        if result:
            return result, time.monotonic() - started
        await asyncio.sleep(0.05)
    raise AssertionError(f"la invalidación no se vio en {timeout_s} s")


@pytest.mark.asyncio
async def test_updated_cambia_el_detalle_en_menos_de_5_segundos(cached_app, bus):  # noqa: F811
    category = f"cat-{uuid.uuid4().hex[:8]}"
    event_id, _ = await _publish_event(rows=2, category=category)
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        before = [await client.get(f"/events/{event_id}") for _ in range(2)]
        assert [r.headers["X-Cache"] for r in before] == ["MISS", "HIT"]

        await sql("UPDATE catalog.events SET title = 'Título nuevo' WHERE id = :id", id=event_id)
        await bus["publish"](message("catalog.event.updated.v1", event_id))

        async def changed():
            resp = await client.get(f"/events/{event_id}")
            return resp if resp.json()["title"] == "Título nuevo" else None

        resp, elapsed = await eventually(changed)

    assert resp.headers["X-Cache"] in ("MISS", "HIT") and elapsed < 5


@pytest.mark.asyncio
async def test_cancelled_oculta_el_evento_la_grilla_y_el_listado(cached_app, bus):  # noqa: F811
    category = f"cat-{uuid.uuid4().hex[:8]}"
    event_id, section_id = await _publish_event(rows=3, category=category)
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        for path in (f"/events/{event_id}", f"/events/{event_id}/sections/{section_id}/seats"):
            assert (await client.get(path)).status_code == 200
        listing = await client.get(f"/events?category={category}")
        assert listing.json()["total"] == 1

        await sql("UPDATE catalog.events SET status = 'CANCELLED', cancelled_at = now() WHERE id = :id", id=event_id)
        await bus["publish"](message("catalog.event.cancelled.v1", event_id))

        async def hidden():
            detail = await client.get(f"/events/{event_id}")
            seats = await client.get(f"/events/{event_id}/sections/{section_id}/seats")
            listed = await client.get(f"/events?category={category}")
            return (detail.status_code, seats.status_code, listed.json()["total"]) == (404, 404, 0)

        _, elapsed = await eventually(hidden)

    assert elapsed < 5


@pytest.mark.asyncio
async def test_updated_y_capacity_changed_conservan_la_grilla_de_asientos(cached_app, bus):  # noqa: F811
    event_id, section_id = await _publish_event(rows=3)
    path = f"/events/{event_id}/sections/{section_id}/seats"
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        assert (await client.get(path)).headers["X-Cache"] == "MISS"
        detail_before = await client.get(f"/events/{event_id}")
        assert detail_before.headers["X-Cache"] == "MISS"

        await bus["publish"](message("catalog.event.updated.v1", event_id))
        await bus["publish"](message("catalog.section.capacity_changed.v1", event_id, section_id))

        # las dos entregas ya se procesaron cuando el contador de generación del detalle llegó a 2
        async def processed():
            return await bus["read_through"].cache.counter(f"catalog:event:{event_id}:gen") >= 2 or None

        await eventually(processed)
        grid = await client.get(path)

    assert grid.headers["X-Cache"] == "HIT"  # el layout no cambió: solo cancelled invalida la grilla


@pytest.mark.asyncio
async def test_la_entrega_triple_no_invalida_el_detalle_de_otros_eventos(cached_app, bus):  # noqa: F811
    event_id, _ = await _publish_event(rows=2)
    other_id, _ = await _publish_event(rows=2)
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        await client.get(f"/events/{event_id}")
        await client.get(f"/events/{other_id}")

        envelope = message("catalog.event.updated.v1", event_id)
        for _ in range(3):
            await bus["publish"](envelope)
        await eventually(lambda: _counter_is(bus, event_id, 3))
        mine, other = await client.get(f"/events/{event_id}"), await client.get(f"/events/{other_id}")

    assert (mine.headers["X-Cache"], other.headers["X-Cache"]) == ("MISS", "HIT")


async def _counter_is(bus, event_id, expected):
    return await bus["read_through"].cache.counter(f"catalog:event:{event_id}:gen") >= expected or None


@pytest.mark.asyncio
async def test_si_redis_cae_durante_la_invalidacion_el_mensaje_se_reintenta_y_luego_se_aplica(cached_app):  # noqa: F811
    import redis.asyncio as redis
    from catalog_app.application.cache_resilience import CacheCircuitBreaker, ResilientCache
    from catalog_app.infrastructure.cache.redis_cache import RedisCache

    event_id, _ = await _publish_event(rows=2)
    real = RedisCache(redis.from_url(_cache_url(), decode_responses=True))
    dead = RedisCache(redis.from_url("redis://127.0.0.1:1/0", decode_responses=True))
    cache = ResilientCache(dead, CacheCircuitBreaker(failures=2, reset_s=0.1), op_timeout_s=0.1)
    await real.set(f"catalog:event:{event_id}", "valor-viejo", ttl_s=60, grace_s=30)

    connection = await aio_pika.connect_robust(amqp_url())
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    spec = dataclasses.replace(CACHE_INVALIDATION_SPEC, queue=f"{prefix}.cache-invalidation", base_delay_s=0.2)
    topology = await declare_topology(channel, f"{prefix}.events", [spec])
    exchange = await channel.get_exchange(f"{prefix}.events")
    consumer = RabbitMQConsumer(channel, spec, CacheInvalidationHandler(cache).handle, RetryPolicy(base_delay_s=0.2))
    await consumer.start()
    try:
        envelope = message("catalog.event.cancelled.v1", event_id)
        await exchange.publish(aio_pika.Message(body=json.dumps(envelope).encode(), message_id=envelope["message_id"]),
                               routing_key=envelope["type"])
        await asyncio.sleep(0.5)
        assert (await real.get(f"catalog:event:{event_id}")).value == "valor-viejo"  # no se pudo invalidar todavía

        cache._inner = real  # Redis vuelve: el reintento con backoff aplica la invalidación

        async def applied():
            return (await real.get(f"catalog:event:{event_id}")) is None or None

        await eventually(applied, timeout_s=10)
    finally:
        await consumer.stop()
        for name in topology.all_queue_names():
            await channel.queue_delete(name)
        await channel.exchange_delete(f"{prefix}.events")
        await connection.close()

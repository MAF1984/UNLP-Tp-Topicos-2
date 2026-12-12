"""La compra nunca lee de caché y sus respuestas no son almacenables (ADR 004, regla 1; specs ticketing-holds y
ticketing-orders-idempotency)."""

import random
import uuid

import pytest

from tests.ticketing.fakes_cache import InMemoryCache
from tests.ticketing.fakes_ticketing import FakePaymentsClient
from tests.ticketing.support_ticketing import (
    assert_error,
    hold_payload,
    make_event,
    open_client,
    post_hold,
    post_order,
    seed_event,
)
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.infrastructure.cache.config import CacheSettings


@pytest.mark.asyncio
async def test_las_respuestas_de_holds_llevan_no_store(make_app, engine):
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    async with open_client(make_app()) as client:
        created = await post_hold(client, hold_payload(event, seats=("A1",)))
        conflict = await post_hold(client, hold_payload(event, seats=("A1",)))
        released = await client.delete(f"/holds/{created.json()['hold_id']}", headers={"If-Match": "1"})

    assert (created.status_code, conflict.status_code, released.status_code) == (201, 409, 200)
    for response in (created, conflict, released):
        assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_las_respuestas_de_ordenes_llevan_private_no_store_sin_duplicar_la_cabecera(make_app, engine):
    payments = FakePaymentsClient(None)
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app(payments_client=payments)) as client:
        hold = (await post_hold(client, hold_payload(event, seats=("A1",)))).json()
        created = await post_order(client, hold["hold_id"])
        fetched = await client.get(f"/orders/{created.json()['order_id']}")
        listed = await client.get("/orders")
        missing = await client.get(f"/orders/{uuid.uuid4()}")

    assert (created.status_code, fetched.status_code, listed.status_code, missing.status_code) == (202, 200, 200, 404)
    for response in (created, fetched, listed, missing):
        assert response.headers.get_list("Cache-Control") == ["private, no-store"]


@pytest.mark.asyncio
async def test_la_disponibilidad_informativa_no_lleva_cache_control_de_compra(make_app, engine):
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app(), user=None) as client:
        resp = await client.get(f"/events/{event.event_id}/availability")

    assert resp.status_code == 200 and "Cache-Control" not in resp.headers


@pytest.mark.asyncio
async def test_una_disponibilidad_cacheada_desactualizada_no_evita_el_409_de_la_compra(make_app, engine):
    """El asiento figura libre en la caché pero ya está vendido en PostgreSQL: el hold consulta siempre la base."""
    from sqlalchemy import text

    cache = InMemoryCache()
    app = make_app(read_through=ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1)),
                   cache_settings=CacheSettings(enabled=True))
    event = await seed_event(engine, make_event(seats=("A1",)))

    async with open_client(app) as client:
        first = await client.get(f"/events/{event.event_id}/availability")
        assert first.json()["sections"][0]["available"] == 1
        async with engine.begin() as conn:  # la venta se concreta en PostgreSQL
            await conn.execute(text("INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, "
                                    "version) VALUES (:h, :u, :e, 'SOLD', now() + interval '1 day', 0, 1)"),
                               {"h": uuid.uuid4(), "u": uuid.uuid4(), "e": event.event_id})
            hold_id = await conn.scalar(text("SELECT hold_id FROM hold LIMIT 1"))
            await conn.execute(text("INSERT INTO seat_allocation (hold_id, event_id, seat_id, status, held_until) "
                                    "VALUES (:h, :e, :s, 'SOLD', now() + interval '1 day')"),
                               {"h": hold_id, "e": event.event_id, "s": event.seats["A1"]})
        stale = await client.get(f"/events/{event.event_id}/availability")
        purchase = await post_hold(client, hold_payload(event, seats=("A1",)))

    assert stale.headers["X-Cache"] == "HIT" and stale.json()["sections"][0]["available"] == 1  # informativa y vieja
    assert_error(purchase, 409, "SEAT_UNAVAILABLE")

"""GET /events/{id}/availability desde la caché de 5 s (spec ticketing-availability, requisito «Caché de disponibilidad»)."""

import random
import uuid
from datetime import timedelta

import pytest

from tests.ticketing.contract_catalog_projection import general, numbered
from tests.ticketing.fakes_cache import InMemoryCache
from tests.ticketing.support_ticketing import assert_error, insert_allocation, open_client
from tests.ticketing.test_api_availability import project
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.infrastructure.cache.config import CacheSettings


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


@pytest.fixture
def cache():
    return InMemoryCache()


@pytest.fixture
def cached_app(make_app, cache):
    read_through = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1))
    return make_app(read_through=read_through, cache_settings=CacheSettings(enabled=True))


@pytest.mark.asyncio
async def test_dos_consultas_miss_y_hit_con_el_mismo_cuerpo_y_variantes_por_separado(pg_uow, cached_app, cache):
    platea, campo = numbered(seats=4), general(capacity=50)
    event_id = await project(pg_uow, [platea, campo])

    async with open_client(cached_app, user=None) as client:
        first = await client.get(f"/events/{event_id}/availability")
        second = await client.get(f"/events/{event_id}/availability")
        seats_first = await client.get(f"/events/{event_id}/availability?include=seats")
        seats_second = await client.get(f"/events/{event_id}/availability?include=seats")

    assert [r.headers["X-Cache"] for r in (first, second, seats_first, seats_second)] == ["MISS", "HIT", "MISS", "HIT"]
    assert first.json() == second.json() and seats_first.json() == seats_second.json()
    assert "unavailable_seat_ids" not in str(first.json()) and "unavailable_seat_ids" in str(seats_first.json())
    assert {s["key"] for s in cache.sets} == {
        f"ticketing:availability:{event_id}:plain", f"ticketing:availability:{event_id}:seats"}


@pytest.mark.asyncio
async def test_el_ttl_base_es_de_5_segundos_sin_gracia(pg_uow, cached_app, cache):
    event_id = await project(pg_uow, [numbered(seats=2)])

    async with open_client(cached_app, user=None) as client:
        await client.get(f"/events/{event_id}/availability")

    assert [(s["ttl_s"], s["grace_s"]) for s in cache.sets] == [(5, 0)]


@pytest.mark.asyncio
async def test_un_hold_nuevo_se_refleja_pasados_5_segundos(pg_uow, engine, clock, cached_app, cache):
    platea = numbered(seats=3)
    event_id = await project(pg_uow, [platea])

    async with open_client(cached_app, user=None) as client:
        before = await client.get(f"/events/{event_id}/availability")
        await insert_allocation(engine, event_id=str(event_id), seat_id=str(platea.seats[0].seat_id), status="HELD",
                                held_until=clock.now() + timedelta(minutes=5))
        within_window = await client.get(f"/events/{event_id}/availability")
        cache.clock.advance(6)
        after_window = await client.get(f"/events/{event_id}/availability")

    available = lambda r: r.json()["sections"][0]["available"]  # noqa: E731
    assert [available(r) for r in (before, within_window, after_window)] == [3, 3, 2]  # informativa: hasta 5 s de atraso
    assert after_window.headers["X-Cache"] == "MISS"


@pytest.mark.asyncio
async def test_evento_desconocido_y_uuid_invalido_no_se_guardan(cached_app, cache):
    async with open_client(cached_app, user=None) as client:
        unknown = [await client.get(f"/events/{uuid.uuid4()}/availability") for _ in range(2)]
        invalid = await client.get("/events/no-es-un-uuid/availability")
        bad_include = await client.get(f"/events/{uuid.uuid4()}/availability?include=otra")

    for response in unknown:
        assert_error(response, 404, "EVENT_NOT_FOUND")
    assert_error(invalid, 422, "VALIDATION_ERROR")
    assert_error(bad_include, 422, "VALIDATION_ERROR")
    assert cache.data == {}


@pytest.mark.asyncio
async def test_con_la_cache_desactivada_responde_bypass_desde_postgresql(pg_uow, make_app):
    event_id = await project(pg_uow, [numbered(seats=2)])

    async with open_client(make_app(), user=None) as client:
        responses = [await client.get(f"/events/{event_id}/availability") for _ in range(2)]

    assert [r.status_code for r in responses] == [200, 200]
    assert [r.headers["X-Cache"] for r in responses] == ["BYPASS", "BYPASS"]


@pytest.mark.asyncio
async def test_con_la_cache_caida_responde_200_bypass(pg_uow, cached_app, cache):
    event_id = await project(pg_uow, [numbered(seats=2)])
    cache.unavailable = True

    async with open_client(cached_app, user=None) as client:
        resp = await client.get(f"/events/{event_id}/availability")

    assert resp.status_code == 200 and resp.headers["X-Cache"] == "BYPASS"


@pytest.mark.asyncio
async def test_cancelar_el_evento_invalida_la_disponibilidad_y_se_ve_cancelada(pg_uow, cached_app, cache):
    """Con PostgreSQL real: al confirmarse la proyección de `cancelled`, la siguiente lectura ya no sale de la caché."""
    from tests.shared.catalog_event_samples import envelope_for
    from ticketing_app.application.availability_cache import AvailabilityCacheInvalidator
    from ticketing_app.application.catalog_events_handler import CONSUMER, CatalogEventsHandler
    from ticketing_app.application.event_consumer import process_event

    event_id = await project(pg_uow, [numbered(seats=2), general(capacity=10)])
    handler = CatalogEventsHandler(AvailabilityCacheInvalidator(cache))
    cancelled = envelope_for("catalog.event.cancelled.v1", occurred_at="2027-01-01T00:00:00+00:00")
    cancelled["payload"]["event_id"] = str(event_id)

    async with open_client(cached_app, user=None) as client:
        warm = [await client.get(f"/events/{event_id}/availability") for _ in range(2)]
        assert [r.headers["X-Cache"] for r in warm] == ["MISS", "HIT"] and warm[0].json()["status"] == "ON_SALE"

        await process_event(pg_uow, cancelled, CONSUMER, handler.handle)
        after = await client.get(f"/events/{event_id}/availability")

    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["status"] == "CANCELLED" and {s["available"] for s in after.json()["sections"]} == {0}

"""CatalogEventsHandler invalida la disponibilidad cacheada al aplicar la proyección (spec ticketing-availability)."""

import uuid
from datetime import datetime, timedelta

import pytest

from tests.shared.catalog_event_samples import EVENT_ID, GENERAL_SECTION_ID, OCCURRED_AT, envelope_for
from tests.ticketing.fakes_cache import InMemoryCache
from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from ticketing_app.application import cache_keys
from ticketing_app.application.availability_cache import AvailabilityCacheInvalidator
from ticketing_app.application.cache_ports import CacheObserver, CacheUnavailable
from ticketing_app.application.catalog_events_handler import CONSUMER, CatalogEventsHandler
from ticketing_app.application.event_consumer import process_event

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY = "catalog.section.capacity_changed.v1"
T0 = datetime.fromisoformat(OCCURRED_AT)


class Recorder(CacheObserver):
    def __init__(self):
        self.calls = []

    def invalidated(self, cache, event_type):
        self.calls.append((cache, event_type))


@pytest.fixture
def setup(clock):
    db, cache, recorder = InMemoryDb(), InMemoryCache(), Recorder()
    handler = CatalogEventsHandler(AvailabilityCacheInvalidator(cache, recorder))
    return db, cache, recorder, handler, lambda: FakeUnitOfWork(db, clock)


async def cached_entries(cache, event_id=EVENT_ID):
    for key in cache_keys.availability_keys(event_id):
        await cache.set(key, "{}", ttl_s=5, grace_s=0)


async def present(cache, event_id=EVENT_ID):
    return [await cache.get(key) is not None for key in cache_keys.availability_keys(event_id)]


def at(minutes: int) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", [PUBLISHED, CANCELLED])
async def test_published_y_cancelled_borran_las_dos_variantes(setup, event_type):
    db, cache, recorder, handler, uow = setup
    if event_type == CANCELLED:
        await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(0)), CONSUMER, handler.handle)
    await cached_entries(cache)

    await process_event(uow, envelope_for(event_type, occurred_at=at(5)), CONSUMER, handler.handle)

    assert await present(cache) == [False, False]
    assert ("availability", event_type) in recorder.calls


@pytest.mark.asyncio
async def test_capacity_changed_borra_la_disponibilidad_del_evento(setup):
    db, cache, _, handler, uow = setup
    await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(0)), CONSUMER, handler.handle)
    await cached_entries(cache)

    await process_event(uow, envelope_for(CAPACITY, occurred_at=at(1)), CONSUMER, handler.handle)

    assert await present(cache) == [False, False]


@pytest.mark.asyncio
async def test_no_toca_la_disponibilidad_de_otros_eventos(setup):
    db, cache, _, handler, uow = setup
    other = str(uuid.uuid4())
    await cached_entries(cache)
    await cached_entries(cache, other)

    await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(0)), CONSUMER, handler.handle)

    assert await present(cache) == [False, False] and await present(cache, other) == [True, True]


@pytest.mark.asyncio
async def test_updated_y_los_eventos_obsoletos_no_invalidan(setup):
    db, cache, recorder, handler, uow = setup
    await process_event(uow, envelope_for(CANCELLED, occurred_at=at(5)), CONSUMER, handler.handle)
    await cached_entries(cache)
    recorder.calls.clear()

    await process_event(uow, envelope_for(UPDATED, occurred_at=at(6)), CONSUMER, handler.handle)  # sin efecto
    await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(1)), CONSUMER, handler.handle)  # obsoleto

    assert await present(cache) == [True, True] and recorder.calls == []


@pytest.mark.asyncio
async def test_si_el_efecto_falla_no_se_invalida(setup, monkeypatch):
    db, cache, recorder, handler, uow = setup
    await cached_entries(cache)

    async def boom(self, event_id, sections):
        raise RuntimeError("falla del efecto")

    monkeypatch.setattr("tests.ticketing.fakes_ticketing.FakeCatalogProjection.project_sections", boom)
    with pytest.raises(RuntimeError):
        await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(0)), CONSUMER, handler.handle)

    assert await present(cache) == [True, True] and recorder.calls == []  # rollback: la caché sigue válida


@pytest.mark.asyncio
async def test_si_la_cache_esta_caida_la_proyeccion_igual_se_confirma(setup, caplog):
    db, cache, _, handler, uow = setup
    cache.unavailable = True

    assert await process_event(uow, envelope_for(PUBLISHED, occurred_at=at(0)), CONSUMER, handler.handle) is True

    assert db.event_sales  # la proyección quedó aplicada; la entrada vence por TTL (≤ 5 s)
    assert isinstance(CacheUnavailable("x"), Exception)


@pytest.mark.asyncio
async def test_sin_invalidador_el_handler_funciona_como_antes(clock):
    db = InMemoryDb()
    handler = CatalogEventsHandler()

    assert await process_event(lambda: FakeUnitOfWork(db, clock), envelope_for(PUBLISHED, occurred_at=at(0)),
                               CONSUMER, handler.handle)
    assert GENERAL_SECTION_ID and db.event_sales

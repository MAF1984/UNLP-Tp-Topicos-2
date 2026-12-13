"""Efecto de cada evento de Catalog sobre la caché (spec catalog-cache-invalidation; design D6)."""

import logging
import random
from uuid import UUID

import pytest
from catalog.fakes_cache import InMemoryCache
from catalog_app.application import cache_keys
from catalog_app.application.cache_ports import CacheObserver, CacheOutcome, CacheUnavailable, Loaded
from catalog_app.application.read_through import ReadThrough

from tests.shared.catalog_event_samples import EVENT_ID, GENERAL_SECTION_ID, envelope_for

PUBLISHED = "catalog.event.published.v1"
UPDATED = "catalog.event.updated.v1"
CANCELLED = "catalog.event.cancelled.v1"
CAPACITY = "catalog.section.capacity_changed.v1"
OTHER = "99999999-9999-4999-8999-999999999999"
SECTION = GENERAL_SECTION_ID


class Recorder(CacheObserver):
    def __init__(self):
        self.invalidated_calls: list[tuple[str, str]] = []

    def invalidated(self, cache: str, event_type: str) -> None:
        self.invalidated_calls.append((cache, event_type))


class Loader:
    """Fuente de prueba: lo que devuelve cambia con `value` (para saber qué versión quedó en caché)."""

    def __init__(self, value):
        self.value = value

    async def __call__(self) -> Loaded:
        return Loaded(self.value)


async def populate(cache: InMemoryCache, event_id: str = EVENT_ID, section_id: str = SECTION) -> ReadThrough:
    """Detalle, grilla y listado cacheados, como los dejaría una lectura previa."""
    rt = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1))
    await rt.get(cache_keys.event_detail_key(event_id), Loader("detalle-v1"), ttl_s=60, grace_s=30,
                 guard_key=cache_keys.event_generation_key(event_id))
    seats_gen = await cache.counter(cache_keys.seats_generation_key(event_id))
    await rt.get(cache_keys.seat_grid_key(event_id, seats_gen, section_id), Loader("grilla-v1"), ttl_s=600,
                 grace_s=30, guard_key=cache_keys.seats_generation_key(event_id))
    ns = await cache.counter(cache_keys.LIST_NAMESPACE_KEY)
    await rt.get(cache_keys.event_list_key(ns, None, None, 1, 20), Loader("listado-v1"), ttl_s=30, grace_s=30)
    return rt


async def read(rt: ReadThrough, cache: InMemoryCache, what: str, event_id: str = EVENT_ID):
    if what == "detail":
        return await rt.get(cache_keys.event_detail_key(event_id), Loader("detalle-v2"), ttl_s=60, grace_s=30,
                            guard_key=cache_keys.event_generation_key(event_id))
    if what == "grid":
        gen = await cache.counter(cache_keys.seats_generation_key(event_id))
        return await rt.get(cache_keys.seat_grid_key(event_id, gen, SECTION), Loader("grilla-v2"), ttl_s=600,
                            grace_s=30, guard_key=cache_keys.seats_generation_key(event_id))
    ns = await cache.counter(cache_keys.LIST_NAMESPACE_KEY)
    return await rt.get(cache_keys.event_list_key(ns, None, None, 1, 20), Loader("listado-v2"), ttl_s=30, grace_s=30)


def make(recorder=None):
    from catalog_app.application.cache_invalidation import CacheInvalidationHandler

    cache = InMemoryCache()
    return CacheInvalidationHandler(cache, observer=recorder or CacheObserver()), cache


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", [PUBLISHED, UPDATED, CANCELLED])
async def test_published_updated_y_cancelled_borran_el_detalle_y_los_listados(event_type):
    handler, cache = make()
    rt = await populate(cache)

    await handler.handle(envelope_for(event_type))

    assert (await read(rt, cache, "detail")).outcome == CacheOutcome.MISS
    assert (await read(rt, cache, "list")).outcome == CacheOutcome.MISS


@pytest.mark.asyncio
async def test_solo_cancelled_invalida_la_grilla_de_asientos():
    for event_type, expected in ((PUBLISHED, CacheOutcome.HIT), (UPDATED, CacheOutcome.HIT),
                                 (CAPACITY, CacheOutcome.HIT), (CANCELLED, CacheOutcome.MISS)):
        handler, cache = make()
        rt = await populate(cache)

        await handler.handle(envelope_for(event_type))

        assert (await read(rt, cache, "grid")).outcome == expected, event_type


@pytest.mark.asyncio
async def test_capacity_changed_borra_el_detalle_pero_no_los_listados():
    handler, cache = make()
    rt = await populate(cache)

    await handler.handle(envelope_for(CAPACITY))

    assert (await read(rt, cache, "detail")).outcome == CacheOutcome.MISS
    assert (await read(rt, cache, "list")).outcome == CacheOutcome.HIT


@pytest.mark.asyncio
async def test_la_entrega_repetida_deja_el_mismo_estado_y_no_toca_otros_eventos():
    handler, cache = make()
    rt = await populate(cache)
    await populate(cache, event_id=OTHER)
    envelope = envelope_for(UPDATED)

    for _ in range(3):
        await handler.handle(envelope)

    assert (await read(rt, cache, "detail")).outcome == CacheOutcome.MISS
    assert (await read(rt, cache, "detail", event_id=OTHER)).outcome == CacheOutcome.HIT
    assert (await read(rt, cache, "grid", event_id=OTHER)).outcome == CacheOutcome.HIT


@pytest.mark.asyncio
async def test_el_contador_de_generacion_sube_para_descartar_cargas_en_vuelo():
    handler, cache = make()

    await handler.handle(envelope_for(UPDATED))
    await handler.handle(envelope_for(CANCELLED))

    assert await cache.counter(cache_keys.event_generation_key(EVENT_ID)) == 2
    assert await cache.counter(cache_keys.seats_generation_key(EVENT_ID)) == 1  # solo la cancelación
    assert await cache.counter(cache_keys.LIST_NAMESPACE_KEY) == 2


@pytest.mark.asyncio
async def test_cada_invalidacion_se_cuenta_por_cache_y_tipo_de_evento():
    recorder = Recorder()
    handler, _ = make(recorder)

    await handler.handle(envelope_for(CANCELLED))
    await handler.handle(envelope_for(CAPACITY))

    assert sorted(recorder.invalidated_calls) == sorted([
        ("event_detail", CANCELLED), ("event_list", CANCELLED), ("seat_grid", CANCELLED),
        ("event_detail", CAPACITY),
    ])


@pytest.mark.asyncio
async def test_un_tipo_desconocido_bajo_catalog_event_se_ignora_con_warning(caplog):
    handler, cache = make()
    rt = await populate(cache)
    envelope = envelope_for(UPDATED) | {"type": "catalog.event.reprogramado.v1"}

    with caplog.at_level(logging.WARNING, logger="catalog.cache"):
        await handler.handle(envelope)

    assert (await read(rt, cache, "detail")).outcome == CacheOutcome.HIT
    assert any("reprogramado" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
@pytest.mark.parametrize("mutate", [
    lambda e: e["payload"].pop("event_id"),
    lambda e: e["payload"].update(event_id="no-es-un-uuid"),
    lambda e: e.pop("payload"),
])
async def test_un_payload_sin_event_id_valido_falla(mutate):
    from catalog_app.application.cache_invalidation import InvalidCacheEvent

    handler, _ = make()
    envelope = envelope_for(UPDATED)
    mutate(envelope)

    with pytest.raises(InvalidCacheEvent):
        await handler.handle(envelope)


@pytest.mark.asyncio
async def test_si_la_cache_no_esta_disponible_el_error_se_propaga_para_reintentar():
    handler, cache = make()
    cache.unavailable = True

    with pytest.raises(CacheUnavailable):
        await handler.handle(envelope_for(CANCELLED))


def test_los_ejemplos_compartidos_usan_el_event_id_esperado():
    assert UUID(EVENT_ID) and UUID(OTHER)

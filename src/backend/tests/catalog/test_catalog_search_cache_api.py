"""Caché de GET /events/search (spec catalog-search-cache): MISS/HIT, claves canónicas, TTL, 422 y degradación."""

import random
from datetime import UTC, datetime, timedelta, timezone

import pytest
from catalog.fakes import InMemoryReadServices
from catalog.fakes_cache import InMemoryCache
from catalog.test_catalog_api import build_test_catalog_app
from catalog.test_catalog_search_api import RecordingSearchPort, _hit
from catalog_app.application import cache_keys
from catalog_app.application.cache_ports import Bump
from catalog_app.application.read_through import ReadThrough
from catalog_app.application.search import EventSearchService, build_criteria
from catalog_app.infrastructure.api.dependencies import (
    get_cache_settings,
    get_event_service,
    get_inventory_service,
    get_read_services,
    get_read_through,
)
from catalog_app.infrastructure.cache.config import CacheSettings
from catalog_app.infrastructure.cache.null_cache import NullCache
from httpx import ASGITransport, AsyncClient


class Env:
    def __init__(self, *, enabled: bool = True):
        self.cache = InMemoryCache()
        self.port = RecordingSearchPort([_hit()])
        self.app, *_ = build_test_catalog_app()
        self.read_through = ReadThrough(self.cache, jitter=0.0, clock=self.cache.clock, rng=random.Random(1))
        self.app.dependency_overrides[get_read_through] = lambda: self.read_through
        self.app.dependency_overrides[get_cache_settings] = lambda: CacheSettings(enabled=enabled)
        services = InMemoryReadServices(
            self.app.dependency_overrides[get_event_service](),
            self.app.dependency_overrides[get_inventory_service](),
            search_service=EventSearchService(search_port=self.port),
        )
        self.app.dependency_overrides[get_read_services] = lambda: services

    def http(self) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=self.app), base_url="http://catalog")

    async def x_cache(self, client, url: str) -> str:
        return (await client.get(url)).headers["X-Cache"]


@pytest.fixture
def env():
    return Env()


@pytest.mark.asyncio
async def test_la_misma_busqueda_es_miss_y_luego_hit_con_el_mismo_cuerpo_y_una_sola_consulta(env):
    async with env.http() as client:
        first = await client.get("/events/search?q=festival&city=La Plata")
        second = await client.get("/events/search?q=festival&city=La Plata")

    assert (first.headers["X-Cache"], second.headers["X-Cache"]) == ("MISS", "HIT")
    assert first.json() == second.json() and first.json()["items"][0]["title"] == "Festival de Jazz"
    assert len(env.port.criteria) == 1


@pytest.mark.asyncio
async def test_un_texto_equivalente_comparte_la_entrada(env):
    async with env.http() as client:
        assert await env.x_cache(client, "/events/search?q=Festival  Jazz") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival jazz") == "HIT"
        assert await env.x_cache(client, "/events/search?q=%20FESTIVAL%20%20jazz%20") == "HIT"


@pytest.mark.asyncio
async def test_parametros_distintos_son_entradas_distintas(env):
    async with env.http() as client:
        assert await env.x_cache(client, "/events/search?q=festival&page=1") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival&page=2") == "MISS"
        assert await env.x_cache(client, "/events/search?q=teatro&page=1") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival&page=1&city=Rosario") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival&page=1") == "HIT"


@pytest.mark.asyncio
async def test_el_orden_efectivo_forma_parte_de_la_clave(env):
    async with env.http() as client:
        assert await env.x_cache(client, "/events/search?q=festival") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival&sort=date") == "MISS"
        assert await env.x_cache(client, "/events/search?q=festival&sort=relevance") == "HIT"  # = el orden por defecto


@pytest.mark.asyncio
async def test_el_ttl_base_es_30_s_y_luego_se_sirve_vencida_dentro_de_la_gracia(env):
    async with env.http() as client:
        await client.get("/events/search?q=festival")
        stored = env.cache.sets[0]
        env.cache.clock.advance(29)
        within_ttl = await env.x_cache(client, "/events/search?q=festival")
        env.cache.clock.advance(2)
        stale = await env.x_cache(client, "/events/search?q=festival")

    assert (stored["ttl_s"], stored["grace_s"]) == (30, 30)
    assert (within_ttl, stale) == ("HIT", "STALE")


@pytest.mark.asyncio
async def test_subir_el_namespace_de_listados_deja_obsoletas_las_busquedas(env):
    async with env.http() as client:
        await client.get("/events/search?q=festival")
        assert await env.x_cache(client, "/events/search?q=festival") == "HIT"

        await env.cache.invalidate(bump=[Bump(cache_keys.LIST_NAMESPACE_KEY)])  # published / updated / cancelled

        assert await env.x_cache(client, "/events/search?q=festival") == "MISS"
    assert len(env.port.criteria) == 2


@pytest.mark.asyncio
async def test_un_cambio_de_capacidad_no_invalida_las_busquedas(env):
    async with env.http() as client:
        await client.get("/events/search?q=festival")
        # capacity_changed solo borra el detalle del evento y no toca el namespace
        await env.cache.invalidate(delete=[cache_keys.event_detail_key("00000000-0000-0000-0000-000000000001")])

        assert await env.x_cache(client, "/events/search?q=festival") == "HIT"


@pytest.mark.asyncio
async def test_los_422_no_se_guardan_en_la_cache(env):
    async with env.http() as client:
        responses = [await client.get("/events/search?page=0") for _ in range(2)]
        inverted = [await client.get("/events/search?min_price_cents=9&max_price_cents=1") for _ in range(2)]

    assert [r.status_code for r in responses + inverted] == [422] * 4
    assert env.cache.sets == [] and env.cache.data == {}


@pytest.mark.asyncio
async def test_con_la_cache_caida_responde_200_desde_la_base_con_bypass(env):
    env.cache.unavailable = True

    async with env.http() as client:
        responses = [await client.get("/events/search?q=festival") for _ in range(2)]

    assert [r.status_code for r in responses] == [200, 200]
    assert [r.headers["X-Cache"] for r in responses] == ["BYPASS", "BYPASS"]
    assert responses[0].json()["items"][0]["title"] == "Festival de Jazz"
    assert len(env.port.criteria) == 2


@pytest.mark.asyncio
async def test_con_la_cache_desactivada_responde_bypass_desde_la_base():
    env = Env(enabled=False)
    env.app.dependency_overrides[get_read_through] = lambda: ReadThrough(NullCache())

    async with env.http() as client:
        responses = [await client.get("/events/search?q=festival") for _ in range(2)]

    assert [r.status_code for r in responses] == [200, 200]
    assert [r.headers["X-Cache"] for r in responses] == ["BYPASS", "BYPASS"]
    assert len(env.port.criteria) == 2


def test_las_fechas_sin_zona_se_interpretan_en_utc_y_las_con_zona_se_convierten():
    naive = build_criteria(starts_from=datetime(2027, 3, 15, 0, 0))
    aware = build_criteria(starts_from=datetime(2027, 3, 14, 21, 0, tzinfo=timezone(timedelta(hours=-3))))

    assert naive.starts_from == aware.starts_from == datetime(2027, 3, 15, tzinfo=UTC)


def test_la_clave_es_canonica_y_cambia_con_el_namespace_la_pagina_y_los_filtros():
    base = cache_keys.event_search_key(3, build_criteria(q="Festival  Jazz"))

    assert base == cache_keys.event_search_key(3, build_criteria(q=" festival jazz "))
    assert base.startswith("catalog:search:3:") and base.endswith(":1:20")
    assert base != cache_keys.event_search_key(4, build_criteria(q="festival jazz"))
    assert base != cache_keys.event_search_key(3, build_criteria(q="festival jazz", page=2))
    assert base != cache_keys.event_search_key(3, build_criteria(q="festival jazz", city="rosario"))
    assert len(base) < 80  # texto libre y fechas van en el hash, no en la clave

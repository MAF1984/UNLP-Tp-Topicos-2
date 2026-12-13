"""Métricas Prometheus de la caché y cabecera `X-Cache` (spec cache-infrastructure: observabilidad; ADR 013)."""

import random

import pytest
from catalog.fakes_cache import InMemoryCache
from catalog_app.application.cache_ports import CacheOutcome, Loaded
from catalog_app.application.cache_resilience import CacheCircuitBreaker
from catalog_app.application.read_through import ReadThrough
from catalog_app.infrastructure.api.middlewares.request_logging import METRICS_REGISTRY
from catalog_app.infrastructure.cache.metrics import PrometheusCacheObserver, bind_breaker


def sample(name: str, **labels) -> float:
    return METRICS_REGISTRY.get_sample_value(name, {"service": "catalog", **labels}) or 0.0


def make(cache=None):
    cache = cache or InMemoryCache()
    return ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1), observer=PrometheusCacheObserver()), cache


async def loader() -> Loaded:
    return Loaded("v")


async def uncacheable() -> Loaded:
    return Loaded("v", cacheable=False)


@pytest.mark.asyncio
async def test_cada_lectura_suma_al_contador_por_cache_y_resultado():
    rt, _ = make()
    before = {o: sample("cache_requests_total", cache="event_detail", outcome=o) for o in ("miss", "hit", "bypass")}

    await rt.get("catalog:event:m1", loader, ttl_s=60, grace_s=30, name="event_detail")
    await rt.get("catalog:event:m1", loader, ttl_s=60, grace_s=30, name="event_detail")
    await rt.get("catalog:event:m2", uncacheable, ttl_s=60, grace_s=30, name="event_detail")

    assert sample("cache_requests_total", cache="event_detail", outcome="miss") - before["miss"] == 1
    assert sample("cache_requests_total", cache="event_detail", outcome="hit") - before["hit"] == 1
    assert sample("cache_requests_total", cache="event_detail", outcome="bypass") - before["bypass"] == 1


@pytest.mark.asyncio
async def test_stale_tambien_se_cuenta_y_cada_cache_tiene_su_etiqueta():
    rt, cache = make()
    await rt.get("catalog:list:0:a", loader, ttl_s=60, grace_s=30, name="event_list")
    cache.clock.advance(70)
    before = sample("cache_requests_total", cache="event_list", outcome="stale")

    await rt.get("catalog:list:0:a", loader, ttl_s=60, grace_s=30, name="event_list")
    await rt.drain()

    assert sample("cache_requests_total", cache="event_list", outcome="stale") - before == 1


def test_las_invalidaciones_se_cuentan_por_tipo_de_evento():
    observer = PrometheusCacheObserver()
    before = sample("cache_invalidations_total", cache="event_detail", event_type="catalog.event.updated.v1")

    observer.invalidated("event_detail", "catalog.event.updated.v1")

    assert sample("cache_invalidations_total", cache="event_detail", event_type="catalog.event.updated.v1") - before == 1


def test_el_estado_del_breaker_se_lee_en_cada_scrape():
    clock = type("C", (), {"now": 100.0, "__call__": lambda self: self.now})()
    breaker = CacheCircuitBreaker(failures=2, reset_s=10, clock=clock)
    bind_breaker(breaker)
    assert sample("cache_breaker_state") == 0  # cerrado

    breaker.record_failure()
    breaker.record_failure()
    assert sample("cache_breaker_state") == 2  # abierto

    clock.now += 11
    assert sample("cache_breaker_state") == 1  # medio abierto


@pytest.mark.asyncio
async def test_get_metrics_expone_las_series_de_la_cache():
    from catalog.test_catalog_api import build_test_catalog_app
    from httpx import ASGITransport, AsyncClient

    rt, _ = make()
    await rt.get("catalog:event:metrics", loader, ttl_s=60, grace_s=30, name="event_detail")
    app, *_ = build_test_catalog_app()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
        body = (await client.get("/metrics")).text

    assert 'cache_requests_total{cache="event_detail",outcome="miss",service="catalog"}' in body
    assert "cache_breaker_state" in body and "cache_invalidations_total" in body


def test_x_cache_refleja_el_resultado_de_la_lectura():
    from catalog_app.infrastructure.api.cache_headers import apply_x_cache
    from fastapi import Response

    for outcome in CacheOutcome:
        response = Response()
        apply_x_cache(response, outcome)
        assert response.headers["X-Cache"] == outcome.value

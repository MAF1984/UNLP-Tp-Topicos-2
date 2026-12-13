"""Configuración `CACHE_*` de Ticketing, adaptador nulo y métricas (spec cache-infrastructure)."""

import random

import pytest
import redis.asyncio as redis

from tests.ticketing.fakes_cache import InMemoryCache
from ticketing_app.application.cache_ports import Bump, CacheObserver, CacheOutcome, Loaded
from ticketing_app.application.cache_resilience import CacheCircuitBreaker, ResilientCache
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.infrastructure.api.middlewares.request_logging import METRICS_REGISTRY
from ticketing_app.infrastructure.cache.config import CacheSettings
from ticketing_app.infrastructure.cache.factory import build_cache, build_read_through
from ticketing_app.infrastructure.cache.metrics import PrometheusCacheObserver, bind_breaker
from ticketing_app.infrastructure.cache.null_cache import NullCache


def test_valores_por_defecto_del_design():
    settings = CacheSettings.from_env({})

    assert settings.enabled is False
    assert (settings.availability_ttl_s, settings.grace_s, settings.jitter) == (5, 0, 0.15)
    assert (settings.op_timeout_ms, settings.breaker_failures, settings.breaker_reset_s) == (100, 5, 10)
    assert (settings.fallback_concurrency, settings.max_concurrent_ops) == (20, 64)


def test_se_puede_configurar_por_variables_de_entorno():
    settings = CacheSettings.from_env({
        "CACHE_ENABLED": "TRUE", "CACHE_REDIS_URL": "redis://otra:6380/2", "CACHE_AVAILABILITY_TTL_S": "3",
        "CACHE_AVAILABILITY_GRACE_S": "2", "CACHE_JITTER": "0.1", "CACHE_OP_TIMEOUT_MS": "250",
    })

    assert settings.enabled is True and settings.redis_url == "redis://otra:6380/2"
    assert (settings.availability_ttl_s, settings.grace_s, settings.jitter, settings.op_timeout_ms) == (3, 2, 0.1, 250)


@pytest.mark.parametrize("value", ["false", "0", "", "no", "tru"])
def test_solo_true_activa_la_cache(value):
    assert CacheSettings.from_env({"CACHE_ENABLED": value}).enabled is False


@pytest.mark.asyncio
async def test_el_adaptador_nulo_no_guarda_nada_y_esta_desactivado():
    cache = NullCache()

    assert cache.enabled is False and await cache.get("k") is None and await cache.counter("k") == 0
    assert await cache.set("k", "v", ttl_s=1, grace_s=1) is False
    await cache.invalidate(delete=["k"], bump=[Bump("g")])


@pytest.mark.asyncio
async def test_con_la_cache_desactivada_no_se_abre_conexion_y_siempre_es_bypass(monkeypatch):
    def explode(*args, **kwargs):  # pragma: no cover - no debe invocarse
        raise AssertionError("no debe abrirse conexión con la caché desactivada")

    monkeypatch.setattr(redis, "from_url", explode)
    settings = CacheSettings.from_env({"CACHE_ENABLED": "false"})
    read_through = build_read_through(settings)
    calls = []

    async def loader() -> Loaded:
        calls.append(1)
        return Loaded("valor")

    results = [await read_through.get("ticketing:availability:1", loader, ttl_s=5, grace_s=0) for _ in range(2)]

    assert isinstance(build_cache(settings), NullCache)
    assert [r.outcome for r in results] == [CacheOutcome.BYPASS] * 2 and len(calls) == 2


def test_con_la_cache_activada_se_construye_redis_con_plazo_y_breaker(monkeypatch):
    seen = {}

    class FakeClient:
        def register_script(self, script):
            return lambda **kwargs: None

    def fake_from_url(url, **kwargs):
        seen.update(url=url, **kwargs)
        return FakeClient()

    monkeypatch.setattr(redis, "from_url", fake_from_url)

    cache = build_cache(CacheSettings.from_env({"CACHE_ENABLED": "true", "CACHE_REDIS_URL": "redis://redis-cache:6379/0"}))

    assert isinstance(cache, ResilientCache) and cache.enabled is True
    assert seen["url"] == "redis://redis-cache:6379/0" and seen["socket_timeout"] == 0.1 and seen["max_connections"] == 64


def sample(name: str, **labels) -> float:
    return METRICS_REGISTRY.get_sample_value(name, {"service": "ticketing", **labels}) or 0.0


@pytest.mark.asyncio
async def test_las_lecturas_se_cuentan_por_resultado_en_las_metricas_de_ticketing():
    cache = InMemoryCache()
    rt = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1), observer=PrometheusCacheObserver())
    before = {o: sample("cache_requests_total", cache="availability", outcome=o) for o in ("miss", "hit")}

    async def loader() -> Loaded:
        return Loaded("v")

    await rt.get("ticketing:availability:m", loader, ttl_s=5, grace_s=0, name="availability")
    await rt.get("ticketing:availability:m", loader, ttl_s=5, grace_s=0, name="availability")

    assert sample("cache_requests_total", cache="availability", outcome="miss") - before["miss"] == 1
    assert sample("cache_requests_total", cache="availability", outcome="hit") - before["hit"] == 1


def test_las_invalidaciones_y_el_estado_del_breaker_se_exponen():
    before = sample("cache_invalidations_total", cache="availability", event_type="catalog.event.cancelled.v1")
    PrometheusCacheObserver().invalidated("availability", "catalog.event.cancelled.v1")
    assert sample("cache_invalidations_total", cache="availability", event_type="catalog.event.cancelled.v1") - before == 1

    clock = type("C", (), {"now": 100.0, "__call__": lambda self: self.now})()
    breaker = CacheCircuitBreaker(failures=2, reset_s=10, clock=clock)
    bind_breaker(breaker)
    assert sample("cache_breaker_state") == 0
    breaker.record_failure()
    breaker.record_failure()
    assert sample("cache_breaker_state") == 2


def test_x_cache_refleja_el_resultado_de_la_lectura():
    from fastapi import Response

    from ticketing_app.infrastructure.api.cache_headers import apply_x_cache

    for outcome in CacheOutcome:
        response = Response()
        apply_x_cache(response, outcome)
        assert response.headers["X-Cache"] == outcome.value
    assert CacheObserver().read("c", CacheOutcome.HIT) is None


@pytest.mark.asyncio
async def test_get_metrics_de_ticketing_expone_las_series_de_la_cache(make_app):
    from tests.ticketing.support_ticketing import open_client

    PrometheusCacheObserver().read("availability", CacheOutcome.HIT)
    async with open_client(make_app(), user=None) as client:
        body = (await client.get("/metrics")).text

    assert 'cache_requests_total{cache="availability",outcome="hit",service="ticketing"}' in body
    assert "cache_breaker_state" in body and "cache_invalidations_total" in body

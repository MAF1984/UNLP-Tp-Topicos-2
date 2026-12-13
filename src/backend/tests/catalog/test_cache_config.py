"""Configuración `CACHE_*`, adaptador nulo y `CACHE_ENABLED` (spec cache-infrastructure: caché desactivada)."""

import pytest
import redis.asyncio as redis
from catalog_app.application.cache_ports import Bump, CacheOutcome, Loaded
from catalog_app.application.cache_resilience import ResilientCache
from catalog_app.infrastructure.cache.config import CacheSettings
from catalog_app.infrastructure.cache.factory import build_cache, build_read_through
from catalog_app.infrastructure.cache.null_cache import NullCache


def test_valores_por_defecto_del_design():
    settings = CacheSettings.from_env({})

    assert settings.enabled is False  # sin la variable, la caché está apagada (solo Compose la enciende)
    assert (settings.detail_ttl_s, settings.list_ttl_s, settings.seats_ttl_s) == (60, 30, 600)
    assert settings.search_ttl_s == 30
    assert (settings.grace_s, settings.jitter) == (30, 0.15)
    assert settings.op_timeout_ms == 100
    assert (settings.breaker_failures, settings.breaker_reset_s, settings.fallback_concurrency) == (5, 10, 20)
    assert settings.max_concurrent_ops == 64


def test_se_puede_configurar_por_variables_de_entorno():
    settings = CacheSettings.from_env({
        "CACHE_ENABLED": "TRUE", "CACHE_REDIS_URL": "redis://otra:6380/2", "CACHE_DETAIL_TTL_S": "120",
        "CACHE_LIST_TTL_S": "15", "CACHE_SEARCH_TTL_S": "20", "CACHE_SEATS_TTL_S": "300", "CACHE_GRACE_S": "10", "CACHE_JITTER": "0.1",
        "CACHE_OP_TIMEOUT_MS": "250", "CACHE_BREAKER_FAILURES": "3", "CACHE_BREAKER_RESET_S": "5",
        "CACHE_FALLBACK_CONCURRENCY": "8",
    })

    assert settings.enabled is True and settings.redis_url == "redis://otra:6380/2"
    assert (settings.detail_ttl_s, settings.list_ttl_s, settings.seats_ttl_s, settings.grace_s) == (120, 15, 300, 10)
    assert settings.search_ttl_s == 20
    assert (settings.jitter, settings.op_timeout_ms) == (0.1, 250)
    assert (settings.breaker_failures, settings.breaker_reset_s, settings.fallback_concurrency) == (3, 5, 8)


@pytest.mark.parametrize("value", ["false", "0", "", "no", "tru"])
def test_solo_true_activa_la_cache(value):
    assert CacheSettings.from_env({"CACHE_ENABLED": value}).enabled is False


@pytest.mark.asyncio
async def test_el_adaptador_nulo_no_guarda_nada_y_esta_desactivado():
    cache = NullCache()

    assert cache.enabled is False
    assert await cache.get("k") is None and await cache.counter("k") == 0
    assert await cache.set("k", "v", ttl_s=1, grace_s=1) is False
    await cache.invalidate(delete=["k"], bump=[Bump("g")])


@pytest.mark.asyncio
async def test_con_la_cache_desactivada_no_se_abre_conexion_y_siempre_es_bypass(monkeypatch):
    def explode(*args, **kwargs):  # pragma: no cover - no debe invocarse
        raise AssertionError("no debe abrirse conexión con la caché desactivada")

    monkeypatch.setattr(redis, "from_url", explode)
    settings = CacheSettings.from_env({"CACHE_ENABLED": "false", "CACHE_REDIS_URL": "redis://redis-cache:6379/0"})
    cache = build_cache(settings)
    read_through = build_read_through(settings)
    calls = []

    async def loader() -> Loaded:
        calls.append(1)
        return Loaded("valor")

    results = [await read_through.get("catalog:event:1", loader, ttl_s=60, grace_s=30) for _ in range(2)]

    assert isinstance(cache, NullCache)
    assert [r.outcome for r in results] == [CacheOutcome.BYPASS, CacheOutcome.BYPASS] and len(calls) == 2


def test_con_la_cache_activada_se_construye_el_adaptador_redis(monkeypatch):
    seen = {}

    class FakeClient:
        def register_script(self, script):
            return lambda **kwargs: None

    def fake_from_url(url, **kwargs):
        seen.update(url=url, **kwargs)
        return FakeClient()

    monkeypatch.setattr(redis, "from_url", fake_from_url)
    settings = CacheSettings.from_env({"CACHE_ENABLED": "true", "CACHE_REDIS_URL": "redis://redis-cache:6379/0",
                                        "CACHE_OP_TIMEOUT_MS": "100"})

    cache = build_cache(settings)

    assert isinstance(cache, ResilientCache) and cache.enabled is True  # Redis envuelto con plazo y breaker
    assert seen["url"] == "redis://redis-cache:6379/0" and seen["socket_timeout"] == 0.1


@pytest.mark.asyncio
async def test_la_app_arranca_y_responde_con_la_cache_desactivada_sin_conectar(monkeypatch):
    """create_app con CACHE_ENABLED=false: el proceso obtiene su ReadThrough sin abrir conexión y atiende HTTP."""
    from catalog.test_catalog_api import build_test_catalog_app
    from catalog_app.infrastructure.cache import factory
    from httpx import ASGITransport, AsyncClient

    def explode(*args, **kwargs):  # pragma: no cover - no debe invocarse
        raise AssertionError("no debe abrirse conexión con la caché desactivada")

    monkeypatch.setattr(redis, "from_url", explode)
    monkeypatch.setenv("CACHE_ENABLED", "false")
    factory.set_read_through(None)  # descarta cualquier instancia previa para reconstruirla desde el entorno
    try:
        app, *_ = build_test_catalog_app()
        read_through = factory.get_read_through()
        assert factory.get_read_through() is read_through  # una instancia por proceso
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
            assert (await client.get("/health")).status_code == 200
    finally:
        factory.set_read_through(None)

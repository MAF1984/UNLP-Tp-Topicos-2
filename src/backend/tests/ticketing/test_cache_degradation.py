"""Degradación con la caché inaccesible (spec cache-infrastructure: «Redis detenido»), con el factory real."""

import os

import pytest

from ticketing_app.application.cache_ports import CacheOutcome, Loaded
from ticketing_app.application.cache_resilience import BreakerState
from ticketing_app.infrastructure.cache.config import CacheSettings
from ticketing_app.infrastructure.cache.factory import build_read_through

pytestmark = pytest.mark.integration


def unreachable_settings(**extra) -> CacheSettings:
    env = {"CACHE_ENABLED": "true", "CACHE_REDIS_URL": "redis://127.0.0.1:1/0", "CACHE_OP_TIMEOUT_MS": "100", **extra}
    return CacheSettings.from_env(env)


class Source:
    def __init__(self):
        self.calls = 0

    async def __call__(self) -> Loaded:
        self.calls += 1
        return Loaded(f"desde-postgresql-{self.calls}")


@pytest.mark.asyncio
async def test_con_redis_inaccesible_las_lecturas_responden_desde_la_fuente_con_bypass_y_sin_errores():
    read_through = build_read_through(unreachable_settings())
    source = Source()

    results = [await read_through.get(f"ticketing:event:{n}", source, ttl_s=60, grace_s=30) for n in range(12)]

    assert [r.outcome for r in results] == [CacheOutcome.BYPASS] * 12
    assert [r.value for r in results] == [f"desde-postgresql-{n}" for n in range(1, 13)] and source.calls == 12


@pytest.mark.asyncio
async def test_tras_5_fallas_el_circuito_queda_abierto_y_ya_no_se_intenta_conectar():
    read_through = build_read_through(unreachable_settings(CACHE_BREAKER_FAILURES="5"))
    source = Source()

    for n in range(5):
        await read_through.get(f"ticketing:event:{n}", source, ttl_s=60, grace_s=30)
    breaker = read_through.cache.breaker
    assert breaker.state == BreakerState.OPEN
    failures_before = breaker.consecutive_failures

    for n in range(5, 15):
        result = await read_through.get(f"ticketing:event:{n}", source, ttl_s=60, grace_s=30)
        assert result.outcome == CacheOutcome.BYPASS

    assert breaker.consecutive_failures == failures_before  # no hubo nuevos intentos contra Redis


@pytest.mark.asyncio
async def test_cuando_redis_vuelve_el_circuito_cierra_y_las_lecturas_vuelven_a_cachearse():
    url = os.getenv("CACHE_REDIS_URL")
    if not url:
        pytest.skip("Requiere el Redis de caché (CACHE_REDIS_URL)")
    import redis.asyncio as redis

    settings = CacheSettings.from_env({"CACHE_ENABLED": "true", "CACHE_REDIS_URL": "redis://127.0.0.1:1/0",
                                        "CACHE_BREAKER_RESET_S": "0.2"})
    read_through = build_read_through(settings)
    source = Source()
    for n in range(5):
        await read_through.get(f"test:deg:{n}", source, ttl_s=60, grace_s=30)
    assert read_through.cache.breaker.state == BreakerState.OPEN

    # «Redis vuelve»: se reemplaza el adaptador interno por uno que apunta a la instancia real.
    from ticketing_app.infrastructure.cache.redis_cache import RedisCache

    client = redis.from_url(url, decode_responses=True)
    read_through.cache._inner = RedisCache(client)
    import asyncio

    await asyncio.sleep(0.3)  # vence la ventana: medio abierto
    key = "test:deg:recovered"
    try:
        first = await read_through.get(key, source, ttl_s=60, grace_s=30)
        second = await read_through.get(key, source, ttl_s=60, grace_s=30)
        assert (first.outcome, second.outcome) == (CacheOutcome.MISS, CacheOutcome.HIT)
        assert read_through.cache.breaker.state == BreakerState.CLOSED
    finally:
        await client.delete(key)
        await client.aclose()

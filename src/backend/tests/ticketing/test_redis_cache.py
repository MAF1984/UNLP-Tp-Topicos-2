"""Adaptador RedisCache contra el `redis-cache` real de Compose (design D2, D5)."""

import asyncio
import os
import time
import uuid

import pytest
import pytest_asyncio

from ticketing_app.application.cache_ports import Bump, CacheUnavailable


def cache_url() -> str:
    url = os.getenv("CACHE_REDIS_URL")
    if not url:
        if os.getenv("REQUIRE_INTEGRATION") == "1":
            pytest.fail("CACHE_REDIS_URL no está definida en el test-runner")
        pytest.skip("Requiere el Redis de caché (CACHE_REDIS_URL); se ejecuta en el contenedor de Compose")
    return url


@pytest_asyncio.fixture
async def redis_client():
    import redis.asyncio as redis

    client = redis.from_url(cache_url(), decode_responses=True)
    yield client
    await client.aclose()


@pytest_asyncio.fixture
async def cache(redis_client):
    from ticketing_app.infrastructure.cache.redis_cache import RedisCache

    yield RedisCache(redis_client)


@pytest.fixture
def prefix(redis_client):
    return f"test:{uuid.uuid4().hex[:8]}:"


@pytest_asyncio.fixture(autouse=True)
async def cleanup(redis_client, prefix):
    yield
    keys = [k async for k in redis_client.scan_iter(match=f"{prefix}*")]
    if keys:
        await redis_client.delete(*keys)


pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_guarda_y_lee_el_valor_tal_cual_con_su_vencimiento_blando(cache, prefix):
    value = '{"título": "Rock Fest\\n2027", "n": 1}\nsegunda línea'
    before = time.time()

    assert await cache.set(f"{prefix}a", value, ttl_s=60, grace_s=30) is True
    entry = await cache.get(f"{prefix}a")

    assert entry.value == value
    assert before + 59 <= entry.soft_expires_at <= time.time() + 60.5
    assert await cache.get(f"{prefix}ausente") is None


@pytest.mark.asyncio
async def test_el_ttl_real_es_el_blando_mas_la_gracia(cache, redis_client, prefix):
    await cache.set(f"{prefix}ttl", "x", ttl_s=60, grace_s=30)

    pttl = await redis_client.pttl(f"{prefix}ttl")

    assert 89_000 <= pttl <= 90_000


@pytest.mark.asyncio
async def test_la_entrada_vencida_sigue_visible_durante_la_gracia_y_luego_desaparece(cache, prefix):
    await cache.set(f"{prefix}g", "x", ttl_s=0.1, grace_s=0.6)
    await asyncio.sleep(0.25)

    stale = await cache.get(f"{prefix}g")
    assert stale is not None and stale.soft_expires_at < time.time()  # vencida (blando) pero servible

    await asyncio.sleep(0.8)
    assert await cache.get(f"{prefix}g") is None  # pasó la gracia: Redis la expulsó


@pytest.mark.asyncio
async def test_los_contadores_arrancan_en_cero_y_el_ttl_es_opcional(cache, redis_client, prefix):
    assert await cache.counter(f"{prefix}gen") == 0

    await cache.invalidate(bump=[Bump(f"{prefix}gen", ttl_s=3600), Bump(f"{prefix}ns")])
    await cache.invalidate(bump=[Bump(f"{prefix}gen", ttl_s=3600), Bump(f"{prefix}ns")])

    assert await cache.counter(f"{prefix}gen") == 2 and await cache.counter(f"{prefix}ns") == 2
    assert 0 < await redis_client.pttl(f"{prefix}gen") <= 3_600_000
    assert await redis_client.pttl(f"{prefix}ns") == -1  # el namespace de listados no vence


@pytest.mark.asyncio
async def test_invalidar_borra_las_claves_y_sube_los_contadores_a_la_vez(cache, prefix):
    await cache.set(f"{prefix}x", "1", ttl_s=60, grace_s=30)
    await cache.set(f"{prefix}y", "2", ttl_s=60, grace_s=30)

    await cache.invalidate(delete=[f"{prefix}x", f"{prefix}y", f"{prefix}no-existe"], bump=[Bump(f"{prefix}gen")])

    assert await cache.get(f"{prefix}x") is None and await cache.get(f"{prefix}y") is None
    assert await cache.counter(f"{prefix}gen") == 1


@pytest.mark.asyncio
async def test_invalidar_sin_nada_que_hacer_no_falla(cache):
    await cache.invalidate()


@pytest.mark.asyncio
async def test_la_escritura_condicional_solo_guarda_si_la_generacion_no_cambio(cache, prefix):
    guard = (f"{prefix}gen", 0)
    assert await cache.set(f"{prefix}d", "viejo", ttl_s=60, grace_s=30, guard=guard) is True

    await cache.invalidate(delete=[f"{prefix}d"], bump=[Bump(f"{prefix}gen")])  # llega la invalidación
    assert await cache.set(f"{prefix}d", "viejo-otra-vez", ttl_s=60, grace_s=30, guard=guard) is False
    assert await cache.get(f"{prefix}d") is None  # un resultado anterior al cambio no repone el valor

    assert await cache.set(f"{prefix}d", "nuevo", ttl_s=60, grace_s=30, guard=(f"{prefix}gen", 1)) is True
    assert (await cache.get(f"{prefix}d")).value == "nuevo"


@pytest.mark.asyncio
async def test_soporta_valores_grandes(cache, prefix):
    grid = '[{"seat_id": "' + "a" * 100 + '"}' + ',{"seat_id": "' + "b" * 100 + '"}' * 3 + "]"
    big = grid * 3_000  # ≈ 1 MB, el orden de magnitud de una grilla de 5.000 asientos

    assert await cache.set(f"{prefix}big", big, ttl_s=60, grace_s=30) is True
    assert (await cache.get(f"{prefix}big")).value == big


@pytest.mark.asyncio
async def test_si_redis_no_responde_se_lanza_cache_unavailable():
    import redis.asyncio as redis

    from ticketing_app.infrastructure.cache.redis_cache import RedisCache

    dead = RedisCache(redis.from_url("redis://127.0.0.1:1/0", decode_responses=True))

    with pytest.raises(CacheUnavailable):
        await dead.get("ticketing:event:1")
    with pytest.raises(CacheUnavailable):
        await dead.set("k", "v", ttl_s=1, grace_s=1)
    with pytest.raises(CacheUnavailable):
        await dead.counter("k")
    with pytest.raises(CacheUnavailable):
        await dead.invalidate(delete=["k"])

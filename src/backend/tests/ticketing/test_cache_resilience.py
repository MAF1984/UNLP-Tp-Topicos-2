"""Plazo por operación, circuit breaker y límite de concurrencia (design D8, spec cache-infrastructure)."""

import asyncio
import random

import pytest

from tests.ticketing.fakes_cache import InMemoryCache
from ticketing_app.application.cache_ports import CacheOutcome, CacheUnavailable, Loaded
from ticketing_app.application.cache_resilience import BreakerState, CacheCircuitBreaker, ResilientCache
from ticketing_app.application.read_through import ReadThrough


class CountingCache(InMemoryCache):
    """Cuenta cuántas veces se contacta realmente a la caché y permite simular lentitud o caída."""

    def __init__(self, clock=None):
        super().__init__(clock)
        self.calls = 0
        self.delay = 0.0

    async def get(self, key):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return await super().get(key)

    async def counter(self, key):
        self.calls += 1
        return await super().counter(key)


def build(failures=5, reset_s=10.0, op_timeout_s=0.05):
    inner = CountingCache()
    breaker = CacheCircuitBreaker(failures=failures, reset_s=reset_s, clock=inner.clock)
    return ResilientCache(inner, breaker, op_timeout_s=op_timeout_s), inner, breaker


async def fail_n(cache, inner, n):
    inner.unavailable = True
    for _ in range(n):
        with pytest.raises(CacheUnavailable):
            await cache.get("k")
    inner.unavailable = False


@pytest.mark.asyncio
async def test_una_operacion_mas_lenta_que_el_plazo_lanza_cache_unavailable_y_cuenta_como_falla():
    cache, inner, breaker = build(op_timeout_s=0.02)
    inner.delay = 0.5

    with pytest.raises(CacheUnavailable):
        await cache.get("k")

    assert breaker.consecutive_failures == 1


@pytest.mark.asyncio
async def test_el_circuito_abre_tras_5_fallas_consecutivas_y_deja_de_contactar_a_la_cache():
    cache, inner, breaker = build()
    await fail_n(cache, inner, 5)
    assert breaker.state == BreakerState.OPEN
    calls = inner.calls

    for _ in range(20):
        with pytest.raises(CacheUnavailable):
            await cache.get("k")

    assert inner.calls == calls  # circuito abierto: ni siquiera se intenta


@pytest.mark.asyncio
async def test_un_exito_reinicia_la_cuenta_de_fallas_consecutivas():
    cache, inner, breaker = build()
    await fail_n(cache, inner, 4)
    assert await cache.get("k") is None  # éxito
    await fail_n(cache, inner, 4)

    assert breaker.state == BreakerState.CLOSED


@pytest.mark.asyncio
async def test_pasada_la_ventana_prueba_una_vez_y_cierra_si_responde():
    cache, inner, breaker = build(reset_s=10)
    await fail_n(cache, inner, 5)
    inner.clock.advance(11)

    assert breaker.state == BreakerState.HALF_OPEN
    assert await cache.get("k") is None  # la prueba pasa
    assert breaker.state == BreakerState.CLOSED
    assert await cache.get("k") is None


@pytest.mark.asyncio
async def test_en_half_open_solo_pasa_una_prueba_a_la_vez():
    cache, inner, breaker = build(reset_s=10, op_timeout_s=1.0)
    await fail_n(cache, inner, 5)
    inner.clock.advance(11)
    inner.delay = 0.1

    results = await asyncio.gather(*[cache.get("k") for _ in range(5)], return_exceptions=True)

    assert sum(r is None for r in results) == 1  # una sola prueba llegó a la caché
    assert sum(isinstance(r, CacheUnavailable) for r in results) == 4


@pytest.mark.asyncio
async def test_si_la_prueba_falla_el_circuito_vuelve_a_abrir_con_una_ventana_nueva():
    cache, inner, breaker = build(reset_s=10)
    await fail_n(cache, inner, 5)
    inner.clock.advance(11)
    inner.unavailable = True

    with pytest.raises(CacheUnavailable):
        await cache.get("k")  # la prueba falla
    assert breaker.state == BreakerState.OPEN
    inner.unavailable = False
    inner.clock.advance(5)
    assert breaker.state == BreakerState.OPEN  # la ventana nueva todavía no venció
    inner.clock.advance(6)
    assert breaker.state == BreakerState.HALF_OPEN


@pytest.mark.asyncio
async def test_todas_las_operaciones_pasan_por_el_breaker():
    cache, inner, breaker = build()
    await fail_n(cache, inner, 5)

    for call in (lambda: cache.counter("k"), lambda: cache.set("k", "v", ttl_s=1, grace_s=1),
                 lambda: cache.invalidate(delete=["k"])):
        with pytest.raises(CacheUnavailable):
            await call()


def test_la_cache_resiliente_hereda_el_estado_activado_de_la_interna():
    cache, inner, _ = build()
    assert cache.enabled is True
    inner.enabled = False
    assert cache.enabled is False


class Concurrency:
    """Fuente que mide cuántas cargas corren a la vez."""

    def __init__(self):
        self.running = self.peak = self.calls = 0

    async def __call__(self) -> Loaded:
        self.calls += 1
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        return Loaded("v")


@pytest.mark.asyncio
async def test_con_la_cache_caida_las_lecturas_directas_respetan_el_limite_de_concurrencia():
    cache = InMemoryCache()
    cache.unavailable = True
    rt = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1), fallback_concurrency=5)
    source = Concurrency()

    results = await asyncio.gather(*[rt.get(f"ticketing:event:{n}", source, ttl_s=60, grace_s=30) for n in range(100)])

    assert source.calls == 100 and source.peak <= 5  # nadie falla: las que sobran esperan su turno
    assert {r.outcome for r in results} == {CacheOutcome.BYPASS}


@pytest.mark.asyncio
async def test_con_la_cache_desactivada_no_se_limita_la_concurrencia():
    class Off(InMemoryCache):
        enabled = False

    cache = Off()
    rt = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1), fallback_concurrency=5)
    source = Concurrency()

    await asyncio.gather(*[rt.get(f"ticketing:event:{n}", source, ttl_s=60, grace_s=30) for n in range(50)])

    assert source.peak > 5


@pytest.mark.asyncio
async def test_una_rafaga_no_supera_el_tope_de_operaciones_simultaneas_ni_se_cuenta_como_falla():
    """Una ráfaga (p. ej. 1.000 lecturas) hace cola en la instancia: la espera no cuenta contra el plazo de Redis."""

    class Peak(CountingCache):
        def __init__(self):
            super().__init__()
            self.running = self.peak = 0

        async def get(self, key):
            self.running += 1
            self.peak = max(self.peak, self.running)
            await asyncio.sleep(0.02)
            self.running -= 1
            return await InMemoryCache.get(self, key)

    inner = Peak()
    breaker = CacheCircuitBreaker(failures=5, reset_s=10, clock=inner.clock)
    cache = ResilientCache(inner, breaker, op_timeout_s=0.1, max_concurrent_ops=10)

    results = await asyncio.gather(*[cache.get(f"k{n}") for n in range(200)], return_exceptions=True)

    assert all(r is None for r in results)  # 200 operaciones × 20 ms ≫ 100 ms, y ninguna falló por plazo
    assert inner.peak <= 10 and breaker.state == BreakerState.CLOSED and breaker.consecutive_failures == 0

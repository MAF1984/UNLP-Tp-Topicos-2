"""Lógica look-aside de Catalog (design D4, D5): HIT, MISS, STALE, BYPASS, jitter y escritura condicional."""

import random

import pytest

from tests.ticketing.fakes_cache import FakeCacheClock, InMemoryCache
from ticketing_app.application.cache_ports import Bump, CacheOutcome, CacheUnavailable, Loaded
from ticketing_app.application.read_through import ReadThrough

KEY = "ticketing:event:1"


def make(cache=None, *, jitter=0.15, seed=7):
    cache = cache or InMemoryCache()
    return ReadThrough(cache, jitter=jitter, clock=cache.clock, rng=random.Random(seed)), cache


class Source:
    """Fuente de datos de prueba: cuenta las cargas y permite cambiar el valor."""

    def __init__(self, value="v1", cacheable=True):
        self.value, self.cacheable, self.calls = value, cacheable, 0

    async def __call__(self) -> Loaded:
        self.calls += 1
        return Loaded(self.value, cacheable=self.cacheable)


@pytest.mark.asyncio
async def test_primer_pedido_es_miss_y_el_segundo_hit_sin_volver_a_cargar():
    rt, _ = make()
    source = Source()

    first = await rt.get(KEY, source, ttl_s=60, grace_s=30)
    second = await rt.get(KEY, source, ttl_s=60, grace_s=30)

    assert (first.outcome, second.outcome) == (CacheOutcome.MISS, CacheOutcome.HIT)
    assert first.value == second.value == "v1" and source.calls == 1


@pytest.mark.asyncio
async def test_un_valor_no_cacheable_responde_bypass_y_no_se_guarda():
    rt, cache = make()
    source = Source(cacheable=False)

    results = [await rt.get(KEY, source, ttl_s=60, grace_s=30) for _ in range(2)]

    assert [r.outcome for r in results] == [CacheOutcome.BYPASS, CacheOutcome.BYPASS]
    assert source.calls == 2 and cache.data == {}


@pytest.mark.asyncio
async def test_entrada_vencida_dentro_de_la_gracia_responde_stale_y_se_renueva_una_vez():
    rt, cache = make()
    source = Source("v1")
    await rt.get(KEY, source, ttl_s=60, grace_s=30)
    source.value = "v2"
    cache.clock.advance(70)  # pasó el vencimiento blando (±15 %), dentro de la gracia

    stale = await rt.get(KEY, source, ttl_s=60, grace_s=30)
    await rt.drain()
    fresh = await rt.get(KEY, source, ttl_s=60, grace_s=30)

    assert (stale.outcome, stale.value) == (CacheOutcome.STALE, "v1")
    assert (fresh.outcome, fresh.value) == (CacheOutcome.HIT, "v2")
    assert source.calls == 2


@pytest.mark.asyncio
async def test_pasada_la_gracia_la_entrada_desaparece_y_es_miss():
    rt, cache = make()
    source = Source()
    await rt.get(KEY, source, ttl_s=60, grace_s=30)
    cache.clock.advance(60 * 1.15 + 30 + 1)

    result = await rt.get(KEY, source, ttl_s=60, grace_s=30)

    assert result.outcome == CacheOutcome.MISS and source.calls == 2


@pytest.mark.asyncio
async def test_si_la_cache_falla_la_lectura_sale_de_la_fuente_con_bypass():
    cache = InMemoryCache()
    cache.unavailable = True
    rt, _ = make(cache)
    source = Source()

    result = await rt.get(KEY, source, ttl_s=60, grace_s=30)

    assert (result.outcome, result.value, source.calls) == (CacheOutcome.BYPASS, "v1", 1)


@pytest.mark.asyncio
async def test_si_falla_solo_la_escritura_la_respuesta_igual_sale_con_bypass():
    cache = InMemoryCache()
    cache.set_unavailable = True
    rt, _ = make(cache)

    result = await rt.get(KEY, Source(), ttl_s=60, grace_s=30)

    assert (result.outcome, result.value) == (CacheOutcome.BYPASS, "v1")


@pytest.mark.asyncio
async def test_una_cache_desactivada_no_se_consulta_y_responde_bypass():
    class Off(InMemoryCache):
        enabled = False

        async def get(self, key):  # pragma: no cover - no debe invocarse
            raise AssertionError("no debe consultarse la caché desactivada")

    rt, _ = make(Off())
    source = Source()

    results = [await rt.get(KEY, source, ttl_s=60, grace_s=30) for _ in range(2)]

    assert [r.outcome for r in results] == [CacheOutcome.BYPASS] * 2 and source.calls == 2


@pytest.mark.asyncio
async def test_el_ttl_lleva_un_jitter_de_mas_o_menos_15_por_ciento():
    rt, cache = make()
    for n in range(100):
        await rt.get(f"ticketing:event:{n}", Source(), ttl_s=60, grace_s=30)

    ttls = [s["ttl_s"] for s in cache.sets]
    assert len(ttls) == 100 and all(51.0 <= t <= 69.0 for t in ttls)
    assert len(set(ttls)) > 50  # no todos iguales: los vencimientos se reparten
    assert {s["grace_s"] for s in cache.sets} == {30}


@pytest.mark.asyncio
async def test_si_la_generacion_cambia_durante_la_carga_el_resultado_no_se_guarda():
    """Una invalidación entre la consulta y el guardado no debe reponer un valor anterior al cambio (D5)."""
    rt, cache = make()
    guard_key = "ticketing:event:1:gen"

    class Racy(Source):
        async def __call__(self) -> Loaded:
            loaded = await super().__call__()
            await cache.invalidate(bump=[Bump(guard_key)])
            return loaded

    source = Racy("viejo")
    first = await rt.get(KEY, source, ttl_s=60, grace_s=30, guard_key=guard_key)
    source.value = "nuevo"
    second = await rt.get(KEY, source, ttl_s=60, grace_s=30, guard_key=guard_key)

    assert first.value == "viejo" and first.outcome == CacheOutcome.MISS  # igual se le entrega a quien lo pidió
    assert cache.sets[0]["stored"] is False
    assert second.value == "nuevo" and source.calls == 2


@pytest.mark.asyncio
async def test_una_falla_del_loader_se_propaga_y_no_deja_nada_guardado():
    rt, cache = make()

    async def boom() -> Loaded:
        raise RuntimeError("base caída")

    with pytest.raises(RuntimeError):
        await rt.get(KEY, boom, ttl_s=60, grace_s=30)
    assert cache.data == {}


def test_cache_unavailable_es_una_excepcion():
    assert issubclass(CacheUnavailable, Exception)


def test_el_reloj_falso_avanza():
    clock = FakeCacheClock(10)
    clock.advance(5)
    assert clock() == 15

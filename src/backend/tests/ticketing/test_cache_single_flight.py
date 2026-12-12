"""Single-flight y renovación en segundo plano (spec cache-infrastructure: protección contra stampede)."""

import asyncio
import random

import pytest

from tests.ticketing.fakes_cache import InMemoryCache
from ticketing_app.application.cache_ports import CacheOutcome, Loaded
from ticketing_app.application.read_through import ReadThrough

KEY = "ticketing:event:9"


def make():
    cache = InMemoryCache()
    return ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1)), cache


class SlowSource:
    """Carga lenta: deja que todas las lecturas concurrentes lleguen antes de que termine."""

    def __init__(self, value="v1", fail=False):
        self.value, self.fail, self.calls = value, fail, 0
        self.release = asyncio.Event()

    async def __call__(self) -> Loaded:
        self.calls += 1
        await self.release.wait()
        if self.fail:
            raise RuntimeError("base caída")
        return Loaded(self.value)


async def run_concurrently(rt, source, n=1000, key=KEY):
    tasks = [asyncio.create_task(rt.get(key, source, ttl_s=60, grace_s=30)) for _ in range(n)]
    await asyncio.sleep(0.05)  # todas quedan esperando la única carga
    source.release.set()
    return tasks


@pytest.mark.asyncio
async def test_mil_lecturas_simultaneas_de_una_clave_ausente_ejecutan_una_sola_carga():
    rt, _ = make()
    source = SlowSource()

    tasks = await run_concurrently(rt, source)
    results = await asyncio.gather(*tasks)

    assert source.calls == 1
    assert {r.value for r in results} == {"v1"} and len(results) == 1000
    assert {r.outcome for r in results} == {CacheOutcome.MISS}


@pytest.mark.asyncio
async def test_si_la_carga_falla_todas_las_esperas_reciben_el_error_y_la_proxima_reintenta():
    rt, cache = make()
    source = SlowSource(fail=True)

    tasks = await run_concurrently(rt, source, n=50)
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert source.calls == 1 and all(isinstance(r, RuntimeError) for r in results)
    assert cache.data == {}
    healthy = SlowSource("v2")
    healthy.release.set()
    assert (await rt.get(KEY, healthy, ttl_s=60, grace_s=30)).value == "v2"  # el fallo no quedó guardado


@pytest.mark.asyncio
async def test_cancelar_a_quien_lidera_la_carga_no_rompe_a_los_demas():
    rt, _ = make()
    source = SlowSource()

    tasks = await run_concurrently(rt, source, n=5)
    leader = tasks[0]
    leader.cancel()
    results = await asyncio.gather(*tasks[1:])

    assert {r.value for r in results} == {"v1"} and source.calls == 1


@pytest.mark.asyncio
async def test_claves_distintas_no_se_agrupan():
    rt, _ = make()
    source = SlowSource()
    source.release.set()

    await asyncio.gather(rt.get("ticketing:event:a", source, ttl_s=60, grace_s=30), rt.get("ticketing:event:b", source, ttl_s=60, grace_s=30))

    assert source.calls == 2


@pytest.mark.asyncio
async def test_la_renovacion_en_segundo_plano_ocurre_una_sola_vez_con_muchas_lecturas_stale():
    rt, cache = make()
    first = SlowSource("v1")
    first.release.set()
    await rt.get(KEY, first, ttl_s=60, grace_s=30)
    cache.clock.advance(70)  # vencida dentro de la gracia
    refresh = SlowSource("v2")

    stale = await asyncio.gather(*[rt.get(KEY, refresh, ttl_s=60, grace_s=30) for _ in range(50)])
    assert {r.outcome for r in stale} == {CacheOutcome.STALE} and {r.value for r in stale} == {"v1"}
    refresh.release.set()
    await rt.drain()

    assert refresh.calls == 1
    assert (await rt.get(KEY, refresh, ttl_s=60, grace_s=30)).value == "v2"


@pytest.mark.asyncio
async def test_si_la_renovacion_falla_se_sigue_sirviendo_el_valor_anterior_sin_error():
    rt, cache = make()
    first = SlowSource("v1")
    first.release.set()
    await rt.get(KEY, first, ttl_s=60, grace_s=30)
    cache.clock.advance(70)
    broken = SlowSource(fail=True)
    broken.release.set()

    result = await rt.get(KEY, broken, ttl_s=60, grace_s=30)
    await rt.drain()  # no debe lanzar

    assert (result.outcome, result.value) == (CacheOutcome.STALE, "v1")


@pytest.mark.asyncio
async def test_una_lectura_que_vio_ausente_la_clave_no_repite_la_carga_si_otra_ya_la_guardo():
    """Ventana entre «la clave no estaba» y «entro a la carga»: la carga ya terminó y la entrada ya está guardada."""

    class SlowFirstGet(InMemoryCache):
        def __init__(self):
            super().__init__()
            self.delay_next_get = 0.0

        async def get(self, key):
            snapshot = await super().get(key)  # lo que vio al empezar
            delay, self.delay_next_get = self.delay_next_get, 0.0
            if delay:
                await asyncio.sleep(delay)
            return snapshot

    cache = SlowFirstGet()
    rt = ReadThrough(cache, jitter=0.0, clock=cache.clock, rng=random.Random(1))
    source = SlowSource()
    source.release.set()

    cache.delay_next_get = 0.05
    late = asyncio.create_task(rt.get(KEY, source, ttl_s=60, grace_s=30))  # ve «ausente» y se demora
    await asyncio.sleep(0.01)
    first = await rt.get(KEY, source, ttl_s=60, grace_s=30)  # carga y guarda mientras la otra todavía espera
    second = await late

    assert first.outcome == CacheOutcome.MISS and second.value == first.value
    assert source.calls == 1  # la segunda reutiliza lo guardado en lugar de volver a cargar

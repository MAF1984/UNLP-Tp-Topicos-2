"""Lectura look-aside con single-flight, `stale-while-revalidate` y jitter (design D4), independiente de Redis."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable

from ticketing_app.application.cache_ports import (
    CacheObserver,
    CacheOutcome,
    CachePort,
    CacheUnavailable,
    Loaded,
    ReadResult,
)

logger = logging.getLogger("ticketing.cache")

Loader = Callable[[], Awaitable[Loaded]]


class ReadThrough:
    """Resuelve una lectura contra la caché y, si hace falta, contra la fuente (PostgreSQL).

    - Una sola carga por clave y por instancia: las lecturas concurrentes comparten su resultado (single-flight).
    - Una entrada vencida pero dentro de la gracia se sirve igual (`STALE`) y se renueva en segundo plano, una vez.
    - Cada TTL lleva un jitter aleatorio para que no venzan todos a la vez.
    - Si la caché falla, la lectura sale de la fuente (`BYPASS`); nunca se propaga el error de la caché.
    """

    def __init__(
        self,
        cache: CachePort,
        *,
        jitter: float = 0.15,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        fallback_concurrency: int | None = None,
        observer: CacheObserver | None = None,
    ):
        self._cache = cache
        self._observer = observer or CacheObserver()
        self._jitter = jitter
        self._clock = clock
        self._rng = rng or random.Random()
        self._inflight: dict[object, asyncio.Future] = {}
        self._refreshing: set[str] = set()
        self._background: set[asyncio.Task] = set()
        # Con la caché activa pero no disponible, limita las cargas directas simultáneas para no avalanchar la base.
        self._fallback = asyncio.Semaphore(fallback_concurrency) if fallback_concurrency else None

    async def get(
        self,
        key: str,
        loader: Loader,
        *,
        ttl_s: float,
        grace_s: float,
        guard_key: str | None = None,
        name: str = "default",
    ) -> ReadResult:
        result = await self._resolve(key, loader, ttl_s, grace_s, guard_key)
        self._observer.read(name, result.outcome)
        return result

    async def _resolve(
        self, key: str, loader: Loader, ttl_s: float, grace_s: float, guard_key: str | None
    ) -> ReadResult:
        if not self._cache.enabled:
            return await self._direct(key, loader)
        try:
            entry = await self._cache.get(key)
        except CacheUnavailable:
            return await self._direct(key, loader)
        if entry is not None:
            if entry.soft_expires_at > self._clock():
                return ReadResult(entry.value, CacheOutcome.HIT)
            self._refresh_in_background(key, loader, ttl_s, grace_s, guard_key)
            return ReadResult(entry.value, CacheOutcome.STALE)
        return await self._flight(key, lambda: self._fetch_and_store(key, loader, ttl_s, grace_s, guard_key))

    async def bypass(self, loader: Loader, *, name: str = "default") -> ReadResult:
        """Lectura directa de la fuente sin consultar la caché (p. ej. si no se pudo armar la clave)."""
        loaded = await self._load_limited(loader)
        result = ReadResult(loaded.value, CacheOutcome.BYPASS)
        self._observer.read(name, result.outcome)
        return result

    @property
    def cache(self) -> CachePort:
        return self._cache

    async def drain(self) -> None:
        """Espera las renovaciones en segundo plano (para tests y para el apagado ordenado)."""
        if self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)

    # ------------------------------------------------------------------ internos
    def _ttl(self, ttl_s: float) -> float:
        return ttl_s * (1 + self._rng.uniform(-self._jitter, self._jitter))

    async def _direct(self, key: str, loader: Loader) -> ReadResult:
        async def produce() -> ReadResult:
            loaded = await self._load_limited(loader)
            return ReadResult(loaded.value, CacheOutcome.BYPASS)

        return await self._flight(("direct", key), produce)

    async def _load_limited(self, loader: Loader) -> Loaded:
        """Carga directa (la caché no está disponible): con el límite de concurrencia si la caché está activada."""
        if self._fallback is None or not self._cache.enabled:
            return await loader()
        async with self._fallback:
            return await loader()

    async def _fetch_and_store(
        self, key: str, loader: Loader, ttl_s: float, grace_s: float, guard_key: str | None
    ) -> ReadResult:
        try:
            # Relectura al entrar a la carga: otra lectura pudo guardar la entrada entre el «ausente» de quien llega
            # y el momento en que su carga empieza (double-checked); así no se repite la consulta a la base.
            current = await self._cache.get(key)
            if current is not None and current.soft_expires_at > self._clock():
                return ReadResult(current.value, CacheOutcome.HIT)
            generation = await self._cache.counter(guard_key) if guard_key else None
        except CacheUnavailable:
            loaded = await self._load_limited(loader)
            return ReadResult(loaded.value, CacheOutcome.BYPASS)
        loaded = await loader()
        if not loaded.cacheable:
            return ReadResult(loaded.value, CacheOutcome.BYPASS)
        guard = (guard_key, generation) if guard_key is not None and generation is not None else None
        try:
            await self._cache.set(key, loaded.value, ttl_s=self._ttl(ttl_s), grace_s=grace_s, guard=guard)
        except CacheUnavailable:
            return ReadResult(loaded.value, CacheOutcome.BYPASS)
        return ReadResult(loaded.value, CacheOutcome.MISS)

    async def _flight(self, flight_key: object, producer: Callable[[], Awaitable[ReadResult]]) -> ReadResult:
        task = self._inflight.get(flight_key)
        if task is None:
            task = asyncio.ensure_future(producer())
            self._inflight[flight_key] = task
            task.add_done_callback(lambda done: self._finish(flight_key, done))
        # shield: si se cancela a quien pidió la carga, las demás lecturas que la comparten no fallan
        return await asyncio.shield(task)

    def _finish(self, flight_key: object, task: asyncio.Future) -> None:
        if self._inflight.get(flight_key) is task:
            del self._inflight[flight_key]
        if not task.cancelled():
            task.exception()  # marca la excepción como leída; las esperas ya la reciben por su cuenta

    def _refresh_in_background(
        self, key: str, loader: Loader, ttl_s: float, grace_s: float, guard_key: str | None
    ) -> None:
        if key in self._refreshing:
            return
        self._refreshing.add(key)

        async def refresh() -> None:
            try:
                await self._flight(key, lambda: self._fetch_and_store(key, loader, ttl_s, grace_s, guard_key))
            except Exception:  # noqa: BLE001 - la renovación nunca rompe a quien ya recibió el valor anterior
                logger.warning("No se pudo renovar %s; se sigue sirviendo el valor anterior", key, exc_info=True)
            finally:
                self._refreshing.discard(key)

        task = asyncio.ensure_future(refresh())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

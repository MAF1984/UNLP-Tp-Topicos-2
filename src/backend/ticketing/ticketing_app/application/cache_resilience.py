"""Plazo por operación y circuit breaker de la caché (design D8). Sin dependencias de Redis."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from enum import IntEnum

from ticketing_app.application.cache_ports import Bump, CacheEntry, CachePort, CacheUnavailable


class BreakerState(IntEnum):
    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CacheCircuitBreaker:
    """Abre tras `failures` fallas consecutivas y no vuelve a contactar a la caché durante `reset_s`.

    Pasada la ventana queda medio abierto: deja pasar una sola prueba a la vez; si responde cierra el circuito y si
    falla lo abre con una ventana nueva. Se usa desde un único event loop (asyncio)."""

    def __init__(self, *, failures: int = 5, reset_s: float = 10.0, clock: Callable[[], float] = time.monotonic):
        self._threshold = failures
        self._reset_s = reset_s
        self._clock = clock
        self._opened_at: float | None = None
        self._probing = False
        self.consecutive_failures = 0

    @property
    def state(self) -> BreakerState:
        if self._opened_at is None:
            return BreakerState.CLOSED
        if self._clock() - self._opened_at >= self._reset_s:
            return BreakerState.HALF_OPEN
        return BreakerState.OPEN

    def before_call(self) -> None:
        state = self.state
        if state == BreakerState.OPEN:
            raise CacheUnavailable("circuito de la caché abierto")
        if state == BreakerState.HALF_OPEN:
            if self._probing:
                raise CacheUnavailable("prueba de la caché en curso")
            self._probing = True

    def record_success(self) -> None:
        self._opened_at = None
        self._probing = False
        self.consecutive_failures = 0

    def record_failure(self) -> None:
        self._probing = False
        self.consecutive_failures += 1
        if self._opened_at is not None or self.consecutive_failures >= self._threshold:
            self._opened_at = self._clock()  # abre, o reabre con una ventana nueva si fallaba la prueba

    def abandon(self) -> None:
        """La llamada se canceló sin resultado: libera la prueba sin contarla como éxito ni falla."""
        self._probing = False


class ResilientCache(CachePort):
    """Decora un `CachePort` con un plazo por operación, el circuit breaker y un tope de operaciones simultáneas.

    El tope (un mamparo) hace que una ráfaga de lecturas haga cola en la instancia en lugar de abrir cientos de
    conexiones; el plazo se mide solo sobre la operación, no sobre la espera de su turno."""

    def __init__(
        self,
        inner: CachePort,
        breaker: CacheCircuitBreaker,
        *,
        op_timeout_s: float = 0.1,
        max_concurrent_ops: int = 64,
    ):
        self._inner = inner
        self.breaker = breaker
        self._timeout = op_timeout_s
        self._gate = asyncio.Semaphore(max_concurrent_ops)

    @property
    def enabled(self) -> bool:  # type: ignore[override]
        return self._inner.enabled

    async def _call(self, operation: Callable[[], Awaitable]):
        self.breaker.before_call()
        try:
            async with self._gate:
                result = await asyncio.wait_for(operation(), self._timeout)
        except (CacheUnavailable, TimeoutError) as error:
            self.breaker.record_failure()
            raise CacheUnavailable(str(error) or "la caché no respondió a tiempo") from error
        except asyncio.CancelledError:
            self.breaker.abandon()
            raise
        self.breaker.record_success()
        return result

    async def get(self, key: str) -> CacheEntry | None:
        return await self._call(lambda: self._inner.get(key))

    async def set(
        self, key: str, value: str, *, ttl_s: float, grace_s: float, guard: tuple[str, int] | None = None
    ) -> bool:
        return await self._call(lambda: self._inner.set(key, value, ttl_s=ttl_s, grace_s=grace_s, guard=guard))

    async def counter(self, key: str) -> int:
        return await self._call(lambda: self._inner.counter(key))

    async def invalidate(self, *, delete: Sequence[str] = (), bump: Sequence[Bump] = ()) -> None:
        return await self._call(lambda: self._inner.invalidate(delete=delete, bump=bump))

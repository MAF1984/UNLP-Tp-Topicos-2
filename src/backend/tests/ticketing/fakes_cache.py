"""Caché en memoria para los tests unitarios de Catalog: cumple el puerto `CachePort` con un reloj inyectable."""

from collections.abc import Sequence

from ticketing_app.application.cache_ports import Bump, CacheEntry, CachePort, CacheUnavailable


class FakeCacheClock:
    def __init__(self, start: float = 1_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class InMemoryCache(CachePort):
    """Respeta vencimiento blando + gracia, contadores y escritura condicional por generación."""

    def __init__(self, clock: FakeCacheClock | None = None):
        self.clock = clock or FakeCacheClock()
        self.data: dict[str, tuple[str, float, float]] = {}  # clave -> (valor, vence blando, vence duro)
        self.counters: dict[str, int] = {}
        self.sets: list[dict] = []  # historial de escrituras (clave, ttl_s, grace_s, guardada)
        self.unavailable = False
        self.set_unavailable = False
        self.get_calls = 0

    def _check(self) -> None:
        if self.unavailable:
            raise CacheUnavailable("caché caída")

    async def get(self, key: str) -> CacheEntry | None:
        self.get_calls += 1
        self._check()
        item = self.data.get(key)
        if item is None or item[2] <= self.clock():
            self.data.pop(key, None)
            return None
        return CacheEntry(value=item[0], soft_expires_at=item[1])

    async def set(self, key: str, value: str, *, ttl_s: float, grace_s: float, guard: tuple[str, int] | None = None) -> bool:
        self._check()
        if self.set_unavailable:
            raise CacheUnavailable("escritura rechazada")
        stored = guard is None or self.counters.get(guard[0], 0) == guard[1]
        self.sets.append({"key": key, "ttl_s": ttl_s, "grace_s": grace_s, "stored": stored})
        if stored:
            self.data[key] = (value, self.clock() + ttl_s, self.clock() + ttl_s + grace_s)
        return stored

    async def counter(self, key: str) -> int:
        self._check()
        return self.counters.get(key, 0)

    async def invalidate(self, *, delete: Sequence[str] = (), bump: Sequence[Bump] = ()) -> None:
        self._check()
        for key in delete:
            self.data.pop(key, None)
        for item in bump:
            self.counters[item.key] = self.counters.get(item.key, 0) + 1

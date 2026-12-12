from collections.abc import Sequence

from ticketing_app.application.cache_ports import Bump, CacheEntry, CachePort


class NullCache(CachePort):
    """Caché desactivada (`CACHE_ENABLED` distinto de `true`): no abre conexiones, no guarda nada y la lectura sale de
    PostgreSQL con `X-Cache: BYPASS`."""

    enabled = False

    async def get(self, key: str) -> CacheEntry | None:
        return None

    async def set(
        self, key: str, value: str, *, ttl_s: float, grace_s: float, guard: tuple[str, int] | None = None
    ) -> bool:
        return False

    async def counter(self, key: str) -> int:
        return 0

    async def invalidate(self, *, delete: Sequence[str] = (), bump: Sequence[Bump] = ()) -> None:
        return None

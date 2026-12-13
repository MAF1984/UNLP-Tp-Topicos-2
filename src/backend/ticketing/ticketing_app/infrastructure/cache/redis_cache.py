import time
from collections.abc import Callable, Sequence

import redis.asyncio as redis
from redis.exceptions import RedisError

from ticketing_app.application.cache_ports import Bump, CacheEntry, CachePort, CacheUnavailable

# Guarda `value` solo si el contador de generación sigue valiendo lo esperado (design D5). Ausente vale 0.
_SET_IF_GENERATION = """
local current = redis.call('GET', KEYS[2])
if current == false then current = '0' end
if current ~= ARGV[3] then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
return 1
"""


def _encode(value: str, soft_expires_at: float) -> str:
    return f"{soft_expires_at:.3f}\n{value}"  # primera línea: vencimiento blando; el resto, el valor sin reescribir


def _decode(raw: str) -> CacheEntry:
    soft, _, value = raw.partition("\n")
    return CacheEntry(value=value, soft_expires_at=float(soft))


class RedisCache(CachePort):
    """Adaptador de `CachePort` sobre Redis. Cualquier falla del cliente se traduce a `CacheUnavailable`."""

    def __init__(self, client: redis.Redis, *, clock: Callable[[], float] = time.time):
        self._client = client
        self._clock = clock
        self._set_if_generation = client.register_script(_SET_IF_GENERATION)

    @classmethod
    def from_url(
        cls, url: str, *, op_timeout_s: float | None = None, max_connections: int | None = None
    ) -> "RedisCache":
        client = redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=op_timeout_s,
            socket_connect_timeout=op_timeout_s,
            max_connections=max_connections,
        )
        return cls(client)

    async def get(self, key: str) -> CacheEntry | None:
        try:
            raw = await self._client.get(key)
        except RedisError as error:
            raise CacheUnavailable(str(error)) from error
        return None if raw is None else _decode(raw)

    async def set(
        self, key: str, value: str, *, ttl_s: float, grace_s: float, guard: tuple[str, int] | None = None
    ) -> bool:
        payload = _encode(value, self._clock() + ttl_s)
        total_ms = max(1, int((ttl_s + grace_s) * 1000))
        try:
            if guard is None:
                await self._client.set(key, payload, px=total_ms)
                return True
            guard_key, generation = guard
            stored = await self._set_if_generation(keys=[key, guard_key], args=[payload, total_ms, generation])
        except RedisError as error:
            raise CacheUnavailable(str(error)) from error
        return bool(stored)

    async def counter(self, key: str) -> int:
        try:
            raw = await self._client.get(key)
        except RedisError as error:
            raise CacheUnavailable(str(error)) from error
        return int(raw) if raw is not None else 0

    async def invalidate(self, *, delete: Sequence[str] = (), bump: Sequence[Bump] = ()) -> None:
        if not delete and not bump:
            return
        try:
            async with self._client.pipeline(transaction=True) as pipe:  # MULTI/EXEC: todo o nada
                if delete:
                    pipe.delete(*delete)
                for item in bump:
                    pipe.incr(item.key)
                    if item.ttl_s is not None:
                        pipe.expire(item.key, item.ttl_s)
                await pipe.execute()
        except RedisError as error:
            raise CacheUnavailable(str(error)) from error

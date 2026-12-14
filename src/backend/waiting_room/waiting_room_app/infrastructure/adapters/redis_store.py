"""Adaptador Redis del Waiting Room: colas por evento y directorio de eventos (ADR 003 rev. 3, design D2 a D4).

Todas las operaciones de un evento son un script Lua atómico, así que varias instancias del servicio comparten el
mismo estado sin perder el orden ni sobreadmitir. Las claves de un evento llevan `{evento}` como *hash tag*.
"""

from collections.abc import Awaitable

from redis.asyncio import Redis
from redis.exceptions import RedisError

from waiting_room_app.application.ports import (
    AdmissionReport,
    Admitted,
    EventDirectory,
    PollKind,
    PollResult,
    QueueStore,
)
from waiting_room_app.domain.errors import QueueUnavailable
from waiting_room_app.domain.models import EventInfo

# KEYS: queue, seen, active, seq | ARGV: user, now
_JOIN = """
local now = tonumber(ARGV[2])
local exp = redis.call('ZSCORE', KEYS[3], ARGV[1])
if exp and tonumber(exp) > now then return {2, tonumber(exp)} end
if not redis.call('ZSCORE', KEYS[1], ARGV[1]) then
  redis.call('ZADD', KEYS[1], redis.call('INCR', KEYS[4]), ARGV[1])
end
redis.call('ZADD', KEYS[2], now, ARGV[1])
return {1, redis.call('ZRANK', KEYS[1], ARGV[1]) + 1, redis.call('ZCARD', KEYS[1])}
"""

# KEYS: queue, seen, active, last_poll | ARGV: user, now, min_interval_ms
_POLL = """
local now = tonumber(ARGV[2])
local interval = tonumber(ARGV[3])
local exp = redis.call('ZSCORE', KEYS[3], ARGV[1])
local admitted = exp and tonumber(exp) > now
if not admitted and not redis.call('ZSCORE', KEYS[1], ARGV[1]) then return {0} end
local last = redis.call('GET', KEYS[4])
if last and now - tonumber(last) < interval then return {3, interval - (now - tonumber(last))} end
redis.call('SET', KEYS[4], ARGV[2], 'PX', interval * 10)
if admitted then return {2, tonumber(exp)} end
redis.call('ZADD', KEYS[2], now, ARGV[1])
return {1, redis.call('ZRANK', KEYS[1], ARGV[1]) + 1, redis.call('ZCARD', KEYS[1])}
"""

# KEYS: queue, seen, active, cycle | ARGV: now, limit, max_active, ttl_ms, presence_ms, cycle_ms, token_prefix
_ADMIT = """
local now = tonumber(ARGV[1])
local last = redis.call('GET', KEYS[4])
if last and now - tonumber(last) < tonumber(ARGV[6]) then return {0, 0, 0} end
redis.call('SET', KEYS[4], ARGV[1], 'PX', tonumber(ARGV[6]) * 10)
local stale = redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', '(' .. (now - tonumber(ARGV[5])))
for _, user in ipairs(stale) do
  redis.call('ZREM', KEYS[1], user)
  redis.call('ZREM', KEYS[2], user)
end
local dead = redis.call('ZRANGEBYSCORE', KEYS[3], '-inf', now)
for _, user in ipairs(dead) do
  redis.call('ZREM', KEYS[3], user)
  redis.call('DEL', ARGV[7] .. user)
end
local free = math.min(tonumber(ARGV[2]), tonumber(ARGV[3]) - redis.call('ZCARD', KEYS[3]))
if free < 0 then free = 0 end
local expires = now + tonumber(ARGV[4])
local out = {#stale, #dead, expires}
if free > 0 then
  for _, user in ipairs(redis.call('ZRANGE', KEYS[1], 0, free - 1)) do
    redis.call('ZREM', KEYS[1], user)
    redis.call('ZREM', KEYS[2], user)
    redis.call('ZADD', KEYS[3], expires, user)
    out[#out + 1] = user
  end
end
return out
"""

# KEYS: active, token | ARGV: user
_RELEASE = """
local removed = redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('DEL', KEYS[2])
return removed
"""

# KEYS: event hash, events set | ARGV: version, requires_queue ('1' o '0'), status, event_id
_UPSERT = """
local current = tonumber(redis.call('HGET', KEYS[1], 'version') or '-1')
if current > tonumber(ARGV[1]) then return 0 end
redis.call('HSET', KEYS[1], 'version', ARGV[1], 'requires_queue', ARGV[2], 'status', ARGV[3])
if ARGV[2] == '1' and ARGV[3] == 'PUBLISHED' then
  redis.call('SADD', KEYS[2], ARGV[4])
else
  redis.call('SREM', KEYS[2], ARGV[4])
end
return 1
"""

EVENTS_SET = "wr:events"


def _key(event_id: str, name: str) -> str:
    return f"wr:{{{event_id}}}:{name}"


async def _guard[T](operation: Awaitable[T]) -> T:
    """Cualquier falla de `redis-queue` se traduce en `QueueUnavailable` (fail closed, ADR 003)."""
    try:
        return await operation
    except (TimeoutError, RedisError, OSError) as error:
        raise QueueUnavailable("redis-queue no responde.") from error


def _poll_result(raw: list) -> PollResult:
    code = int(raw[0])
    if code == 0:
        return PollResult(PollKind.ABSENT)
    if code == 2:
        return PollResult(PollKind.ADMITTED, expires_at_ms=int(raw[1]))
    if code == 3:
        return PollResult(PollKind.LIMITED, retry_after_ms=max(1, int(raw[1])))
    return PollResult(PollKind.WAITING, position=int(raw[1]), queue_length=int(raw[2]))


class RedisQueueStore(QueueStore):
    def __init__(self, client: Redis) -> None:
        self._redis = client
        self._join = client.register_script(_JOIN)
        self._poll = client.register_script(_POLL)
        self._admit = client.register_script(_ADMIT)
        self._release = client.register_script(_RELEASE)

    async def join(self, event_id: str, user_id: str, now_ms: int) -> PollResult:
        keys = [_key(event_id, n) for n in ("queue", "seen", "active", "seq")]
        return _poll_result(await _guard(self._join(keys=keys, args=[user_id, now_ms])))

    async def poll(self, event_id: str, user_id: str, now_ms: int, min_interval_ms: int) -> PollResult:
        keys = [_key(event_id, n) for n in ("queue", "seen", "active")] + [_key(event_id, f"poll:{user_id}")]
        return _poll_result(await _guard(self._poll(keys=keys, args=[user_id, now_ms, min_interval_ms])))

    async def leave(self, event_id: str, user_id: str) -> None:
        async def run() -> None:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.zrem(_key(event_id, "queue"), user_id)
                pipe.zrem(_key(event_id, "seen"), user_id)
                await pipe.execute()

        await _guard(run())

    async def admit(
        self,
        event_id: str,
        now_ms: int,
        *,
        limit: int,
        max_active: int,
        token_ttl_ms: int,
        presence_timeout_ms: int,
        cycle_ms: int,
    ) -> AdmissionReport:
        keys = [_key(event_id, n) for n in ("queue", "seen", "active", "cycle")]
        args = [now_ms, limit, max_active, token_ttl_ms, presence_timeout_ms, cycle_ms, _key(event_id, "tok:")]
        raw = await _guard(self._admit(keys=keys, args=args))
        expires_at = int(raw[2])
        admitted = tuple(Admitted(str(user), expires_at) for user in raw[3:])
        return AdmissionReport(admitted, abandoned=int(raw[0]), expired=int(raw[1]))

    async def release(self, event_id: str, user_id: str) -> bool:
        keys = [_key(event_id, "active"), _key(event_id, f"tok:{user_id}")]
        return bool(await _guard(self._release(keys=keys, args=[user_id])))

    async def get_token(self, event_id: str, user_id: str) -> str | None:
        return await _guard(self._redis.get(_key(event_id, f"tok:{user_id}")))

    async def set_token(self, event_id: str, user_id: str, token: str, ttl_ms: int) -> str:
        async def run() -> str:
            key = _key(event_id, f"tok:{user_id}")
            await self._redis.set(key, token, nx=True, px=ttl_ms)
            return await self._redis.get(key) or token

        return await _guard(run())

    async def stats(self, event_id: str) -> tuple[int, int]:
        async def run() -> tuple[int, int]:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.zcard(_key(event_id, "queue"))
                pipe.zcard(_key(event_id, "active"))
                queued, active = await pipe.execute()
            return int(queued), int(active)

        return await _guard(run())


class RedisEventDirectory(EventDirectory):
    def __init__(self, client: Redis) -> None:
        self._redis = client
        self._upsert = client.register_script(_UPSERT)

    async def upsert(self, info: EventInfo) -> bool:
        keys = [f"wr:event:{info.event_id}", EVENTS_SET]
        args = [info.version_ms, "1" if info.requires_queue else "0", info.status, info.event_id]
        return bool(await _guard(self._upsert(keys=keys, args=args)))

    async def get(self, event_id: str) -> EventInfo | None:
        data = await _guard(self._redis.hgetall(f"wr:event:{event_id}"))
        if not data:
            return None
        return EventInfo(
            event_id=event_id,
            requires_queue=data.get("requires_queue") == "1",
            status=data.get("status", "PUBLISHED"),
            version_ms=int(data.get("version", 0)),
        )

    async def queue_event_ids(self) -> list[str]:
        return sorted(await _guard(self._redis.smembers(EVENTS_SET)))

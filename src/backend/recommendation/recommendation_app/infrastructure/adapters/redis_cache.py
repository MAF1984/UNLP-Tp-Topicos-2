"""Adaptador de caché Redis con TTL de 10 minutos e invalidación best-effort (ADR 004 / ADR 007)."""

import json
from typing import Any

from redis.asyncio import Redis

from recommendation_app.application.ports import RecoCachePort


class RedisCacheAdapter(RecoCachePort):
    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    async def get_json(self, key: str) -> dict[str, Any] | None:
        raw = await self._redis.get(key)
        if raw is None:
            return None
        return json.loads(raw)

    async def set_json(self, key: str, value: dict[str, Any], ttl_seconds: int = 600) -> None:
        await self._redis.set(key, json.dumps(value), ex=ttl_seconds)

    async def invalidate_user(self, user_id: str) -> None:
        pattern = f"byteticket:reco:u:{user_id}:*"
        keys = [k async for k in self._redis.scan_iter(match=pattern, count=100)]
        if keys:
            await self._redis.delete(*keys)

    async def invalidate_all(self) -> None:
        keys = [k async for k in self._redis.scan_iter(match="byteticket:reco:*", count=200)]
        if keys:
            await self._redis.delete(*keys)

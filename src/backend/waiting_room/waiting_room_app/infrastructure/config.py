"""Configuración por variables de entorno `WR_*` (design D1 y D4)."""

import os
from collections.abc import Mapping

from waiting_room_app.domain.policy import WaitingRoomSettings

DEFAULT_REDIS_URL = "redis://redis-queue:6379/0"


def settings_from_env(env: Mapping[str, str] | None = None) -> WaitingRoomSettings:
    env = os.environ if env is None else env
    defaults = WaitingRoomSettings()

    def number(name: str, default, cast=int):
        raw = env.get(name)
        return default if raw in (None, "") else cast(raw)

    return WaitingRoomSettings(
        admit_per_second=number("WR_ADMIT_PER_SECOND", defaults.admit_per_second),
        max_active=number("WR_MAX_ACTIVE", defaults.max_active),
        token_ttl_s=number("WR_TOKEN_TTL_S", defaults.token_ttl_s),
        presence_timeout_s=number("WR_PRESENCE_TIMEOUT_S", defaults.presence_timeout_s),
        min_poll_interval_ms=number("WR_MIN_POLL_INTERVAL_MS", defaults.min_poll_interval_ms),
        poll_min_ms=number("WR_POLL_MIN_MS", defaults.poll_min_ms),
        poll_max_ms=number("WR_POLL_MAX_MS", defaults.poll_max_ms),
        jitter=number("WR_POLL_JITTER", defaults.jitter, float),
    )


def redis_url(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return env.get("WR_REDIS_URL") or DEFAULT_REDIS_URL


def amqp_url(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    user, password = env.get("RABBITMQ_USER", "guest"), env.get("RABBITMQ_PASSWORD", "guest")
    host, port = env.get("RABBITMQ_HOST", "rabbitmq"), env.get("RABBITMQ_PORT", "5672")
    return env.get("RABBITMQ_URL") or f"amqp://{user}:{password}@{host}:{port}/"

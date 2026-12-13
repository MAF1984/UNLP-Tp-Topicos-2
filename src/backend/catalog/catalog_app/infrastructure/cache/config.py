from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_REDIS_URL = "redis://localhost:6379/0"


@dataclass(frozen=True)
class CacheSettings:
    """Configuración de la caché de lectura de Catalog (variables `CACHE_*`, design D2, D3 y D8)."""

    enabled: bool = False
    redis_url: str = DEFAULT_REDIS_URL
    detail_ttl_s: float = 60
    list_ttl_s: float = 30
    search_ttl_s: float = 30
    seats_ttl_s: float = 600
    grace_s: float = 30
    jitter: float = 0.15
    op_timeout_ms: int = 100
    breaker_failures: int = 5
    breaker_reset_s: float = 10
    fallback_concurrency: int = 20
    max_concurrent_ops: int = 64

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "CacheSettings":
        def number(name: str, default: float, cast=float):
            raw = env.get(name)
            return default if raw in (None, "") else cast(raw)

        return cls(
            enabled=env.get("CACHE_ENABLED", "false").strip().lower() == "true",
            redis_url=env.get("CACHE_REDIS_URL") or DEFAULT_REDIS_URL,
            detail_ttl_s=number("CACHE_DETAIL_TTL_S", cls.detail_ttl_s),
            list_ttl_s=number("CACHE_LIST_TTL_S", cls.list_ttl_s),
            search_ttl_s=number("CACHE_SEARCH_TTL_S", cls.search_ttl_s),
            seats_ttl_s=number("CACHE_SEATS_TTL_S", cls.seats_ttl_s),
            grace_s=number("CACHE_GRACE_S", cls.grace_s),
            jitter=number("CACHE_JITTER", cls.jitter),
            op_timeout_ms=number("CACHE_OP_TIMEOUT_MS", cls.op_timeout_ms, int),
            breaker_failures=number("CACHE_BREAKER_FAILURES", cls.breaker_failures, int),
            breaker_reset_s=number("CACHE_BREAKER_RESET_S", cls.breaker_reset_s),
            fallback_concurrency=number("CACHE_FALLBACK_CONCURRENCY", cls.fallback_concurrency, int),
            max_concurrent_ops=number("CACHE_MAX_CONCURRENT_OPS", cls.max_concurrent_ops, int),
        )

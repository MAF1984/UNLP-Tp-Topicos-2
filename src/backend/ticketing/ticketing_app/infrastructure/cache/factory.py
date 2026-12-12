import os

from ticketing_app.application.cache_ports import CachePort
from ticketing_app.application.cache_resilience import CacheCircuitBreaker, ResilientCache
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.infrastructure.cache.config import CacheSettings
from ticketing_app.infrastructure.cache.metrics import PrometheusCacheObserver, bind_breaker
from ticketing_app.infrastructure.cache.null_cache import NullCache
from ticketing_app.infrastructure.cache.redis_cache import RedisCache


def build_cache(settings: CacheSettings) -> CachePort:
    """Redis si la caché está activada; con la caché apagada no se abre ninguna conexión."""
    if not settings.enabled:
        return NullCache()
    op_timeout_s = settings.op_timeout_ms / 1000
    breaker = CacheCircuitBreaker(failures=settings.breaker_failures, reset_s=settings.breaker_reset_s)
    bind_breaker(breaker)
    redis_cache = RedisCache.from_url(
        settings.redis_url, op_timeout_s=op_timeout_s, max_connections=settings.max_concurrent_ops
    )
    return ResilientCache(
        redis_cache, breaker, op_timeout_s=op_timeout_s, max_concurrent_ops=settings.max_concurrent_ops
    )


def build_read_through(settings: CacheSettings) -> ReadThrough:
    return ReadThrough(
        build_cache(settings),
        jitter=settings.jitter,
        fallback_concurrency=settings.fallback_concurrency,
        observer=PrometheusCacheObserver(),
    )


_settings: CacheSettings | None = None
_read_through: ReadThrough | None = None


def get_settings() -> CacheSettings:
    global _settings
    if _settings is None:
        _settings = CacheSettings.from_env(os.environ)
    return _settings


def get_read_through() -> ReadThrough:
    """Una instancia por proceso: el single-flight y las renovaciones en segundo plano son por instancia."""
    global _read_through
    if _read_through is None:
        _read_through = build_read_through(get_settings())
    return _read_through


def set_read_through(read_through: ReadThrough | None, settings: CacheSettings | None = None) -> None:
    """Reemplaza la instancia (tests) o la descarta para que se vuelva a construir desde el entorno."""
    global _read_through, _settings
    _read_through, _settings = read_through, settings

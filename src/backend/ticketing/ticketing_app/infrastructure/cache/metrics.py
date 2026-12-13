from prometheus_client import Counter, Gauge

from ticketing_app.application.cache_ports import CacheObserver, CacheOutcome
from ticketing_app.application.cache_resilience import CacheCircuitBreaker
from ticketing_app.infrastructure.api.middlewares.request_logging import METRICS_REGISTRY

SERVICE = "ticketing"

CACHE_REQUESTS_TOTAL = Counter(
    "cache_requests_total",
    "Lecturas de la caché por resultado (hit, miss, stale, bypass).",
    labelnames=("service", "cache", "outcome"),
    registry=METRICS_REGISTRY,
)
CACHE_INVALIDATIONS_TOTAL = Counter(
    "cache_invalidations_total",
    "Invalidaciones de la caché por tipo de evento de dominio.",
    labelnames=("service", "cache", "event_type"),
    registry=METRICS_REGISTRY,
)
CACHE_BREAKER_STATE = Gauge(
    "cache_breaker_state",
    "Estado del circuit breaker de la caché: 0 cerrado, 1 medio abierto, 2 abierto.",
    labelnames=("service",),
    registry=METRICS_REGISTRY,
)


class PrometheusCacheObserver(CacheObserver):
    def read(self, cache: str, outcome: CacheOutcome) -> None:
        CACHE_REQUESTS_TOTAL.labels(service=SERVICE, cache=cache, outcome=outcome.value.lower()).inc()

    def invalidated(self, cache: str, event_type: str) -> None:
        CACHE_INVALIDATIONS_TOTAL.labels(service=SERVICE, cache=cache, event_type=event_type).inc()


def bind_breaker(breaker: CacheCircuitBreaker) -> None:
    """El estado se calcula en cada scrape: el paso de abierto a medio abierto ocurre por tiempo, sin llamadas."""
    CACHE_BREAKER_STATE.labels(service=SERVICE).set_function(lambda: int(breaker.state))

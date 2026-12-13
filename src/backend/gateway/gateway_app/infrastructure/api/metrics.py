"""Métricas HTTP Prometheus del API Gateway (ADR 005 & ADR 013)."""

import os

from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server

METRICS_REGISTRY = CollectorRegistry()

HTTP_SERVER_DURATION = Histogram(
    "http_server_duration_seconds",
    "Duración total de solicitudes HTTP en segundos.",
    labelnames=("service", "route", "method", "status_class"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=METRICS_REGISTRY,
)

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total de solicitudes HTTP procesadas.",
    labelnames=("service", "route", "method", "status_code", "outcome"),
    registry=METRICS_REGISTRY,
)

HTTP_AUTH_DURATION = Histogram(
    "http_auth_duration_seconds",
    "Duración de autenticación y autorización en segundos.",
    labelnames=("service", "outcome"),
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
    registry=METRICS_REGISTRY,
)

_metrics_server_started = False


def status_class(status_code: int) -> str:
    return f"{status_code // 100}xx"


def record_request_metrics(
    *,
    service: str,
    route: str | None,
    method: str,
    status_code: int,
    duration_seconds: float,
    outcome: str,
    auth_seconds: float | None = None,
) -> None:
    route_label = route or "unmatched"
    HTTP_SERVER_DURATION.labels(
        service=service,
        route=route_label,
        method=method,
        status_class=status_class(status_code),
    ).observe(max(duration_seconds, 0.0))
    HTTP_REQUESTS_TOTAL.labels(
        service=service,
        route=route_label,
        method=method,
        status_code=str(status_code),
        outcome=outcome,
    ).inc()
    if auth_seconds is not None and auth_seconds > 0.0:
        HTTP_AUTH_DURATION.labels(service=service, outcome=outcome).observe(auth_seconds)


def start_internal_metrics_server() -> None:
    """Expone /metrics en un puerto interno dedicado (solo red Docker, nunca publicado al host)."""
    global _metrics_server_started
    if _metrics_server_started or os.getenv("METRICS_SERVER_ENABLED", "false").lower() != "true":
        return
    port = int(os.getenv("METRICS_PORT", "9100"))
    start_http_server(port, registry=METRICS_REGISTRY)
    _metrics_server_started = True

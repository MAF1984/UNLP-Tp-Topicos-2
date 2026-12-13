"""Middleware de bitácora JSON sanitizada, propagación W3C traceparent y métricas Prometheus (ADR 005 & ADR 013)."""

import json
import logging
import re
import secrets
import sys
import time
import uuid
from datetime import UTC, datetime

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from ticketing_app.infrastructure.tracing import request_id_var, trace_id_var, traceparent_var

SERVICE_NAME = "ticketing"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")

logger = logging.getLogger("ticketing.access")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)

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
REFUNDS_TOTAL = Counter(
    "ticketing_refunds_total",
    "Total de transiciones de devoluciones en Ticketing (ADR 008 rev. 2).",
    labelnames=("status", "kind"),
    registry=METRICS_REGISTRY,
)


def record_refund_metric(status: str, kind: str) -> None:
    REFUNDS_TOTAL.labels(status=status, kind=kind).inc()


def _validate_request_id(raw: str | None) -> str:
    return raw if raw and _REQUEST_ID_RE.match(raw) else str(uuid.uuid4())


def _validate_traceparent(raw: str | None) -> tuple[str, str]:
    if raw:
        match = _TRACEPARENT_RE.match(raw.strip())
        if match:
            return raw.strip(), match.group(1)
    trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    return f"00-{trace_id}-{span_id}-01", trace_id


def _classify_outcome(status_code: int) -> str:
    if status_code in (401, 403):
        return "AUTH_FAILED"
    if 200 <= status_code < 400:
        return "OK"
    if 400 <= status_code < 500:
        return "CLIENT_ERROR"
    return "SERVER_ERROR"


def _route_template(request: Request) -> str | None:
    route = request.scope.get("route")
    return getattr(route, "path", None)


def metrics_response() -> Response:
    return Response(content=generate_latest(METRICS_REGISTRY), media_type=CONTENT_TYPE_LATEST)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Emite 1 registro JSON por request (salvo /metrics), propaga traceparent y actualiza métricas Prometheus."""

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path == "/metrics":
            return await call_next(request)

        start = time.perf_counter()
        request_id = _validate_request_id(request.headers.get("X-Request-ID"))
        traceparent, trace_id = _validate_traceparent(request.headers.get("traceparent"))
        request.state.request_id = request_id
        request.state.trace_id = trace_id
        request.state.traceparent = traceparent
        trace_id_token = trace_id_var.set(trace_id)
        request_id_token = request_id_var.set(request_id)
        traceparent_token = traceparent_var.set(traceparent)

        status_code = 500
        error_class: str | None = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            response.headers["X-Request-ID"] = request_id
            response.headers["traceparent"] = traceparent
            response.headers["X-Response-Time-Ms"] = str(duration_ms)
            return response
        except Exception as exc:
            error_class = type(exc).__name__
            raise
        finally:
            duration_s = time.perf_counter() - start
            route = _route_template(request)
            outcome = _classify_outcome(status_code)
            route_label = route or "unmatched"
            HTTP_SERVER_DURATION.labels(
                service=SERVICE_NAME,
                route=route_label,
                method=request.method,
                status_class=f"{status_code // 100}xx",
            ).observe(max(duration_s, 0.0))
            HTTP_REQUESTS_TOTAL.labels(
                service=SERVICE_NAME,
                route=route_label,
                method=request.method,
                status_code=str(status_code),
                outcome=outcome,
            ).inc()
            record: dict[str, object] = {
                "timestamp": datetime.now(UTC).isoformat(),
                "service": SERVICE_NAME,
                "request_id": request_id,
                "trace_id": trace_id,
                "method": request.method,
                "path": request.url.path,
                "route": route,
                "status_code": status_code,
                "duration_ms": round(duration_s * 1000.0, 2),
                "outcome": outcome,
            }
            if error_class is not None:
                record["error_class"] = error_class
            logger.info(json.dumps(record))
            trace_id_var.reset(trace_id_token)
            request_id_var.reset(request_id_token)
            traceparent_var.reset(traceparent_token)

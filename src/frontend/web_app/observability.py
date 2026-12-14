"""X-Request-ID, traceparent W3C, bitácora JSON ADR 005, métricas Prometheus y Cache-Control: no-store."""

import json
import logging
import re
import secrets
import sys
import time
import uuid
from datetime import UTC, datetime

from flask import Flask, Response, g, request, session
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

SERVICE_NAME = "web"
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
access_logger = logging.getLogger("web_app.access")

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


def _configure_access_logger() -> None:
    if not access_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        access_logger.addHandler(handler)
    access_logger.setLevel(logging.INFO)
    # Evita duplicar la línea con el handler raíz que instala gunicorn.
    access_logger.propagate = False


def new_request_id(raw: str | None) -> str:
    return raw if raw and _REQUEST_ID_RE.fullmatch(raw) else str(uuid.uuid4())


def new_traceparent(raw: str | None) -> tuple[str, str]:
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


def _user_role() -> str | None:
    try:
        return session.get("role")
    except Exception:  # la bitácora nunca debe romper la respuesta
        return None


def metrics_response() -> Response:
    return Response(generate_latest(METRICS_REGISTRY), mimetype=CONTENT_TYPE_LATEST)


def init_observability(app: Flask) -> None:
    _configure_access_logger()

    @app.before_request
    def _start_request():
        g.started_at = time.perf_counter()
        g.request_id = new_request_id(request.headers.get("X-Request-ID"))
        traceparent, trace_id = new_traceparent(request.headers.get("traceparent"))
        g.traceparent = traceparent
        g.trace_id = trace_id

    @app.after_request
    def _finish_request(response):
        if request.path == "/metrics":
            return response

        request_id = getattr(g, "request_id", None) or str(uuid.uuid4())
        traceparent = getattr(g, "traceparent", None)
        trace_id = getattr(g, "trace_id", None)
        if not traceparent or not trace_id:
            traceparent, trace_id = new_traceparent(None)
        started_at = getattr(g, "started_at", time.perf_counter())
        duration_s = max(time.perf_counter() - started_at, 0.0)
        route = request.url_rule.rule if request.url_rule else "unmatched"
        outcome = _classify_outcome(response.status_code)

        response.headers["X-Request-ID"] = request_id
        response.headers["traceparent"] = traceparent
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=3600"
        else:
            response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")

        HTTP_SERVER_DURATION.labels(
            service=SERVICE_NAME,
            route=route,
            method=request.method,
            status_class=f"{response.status_code // 100}xx",
        ).observe(duration_s)
        HTTP_REQUESTS_TOTAL.labels(
            service=SERVICE_NAME,
            route=route,
            method=request.method,
            status_code=str(response.status_code),
            outcome=outcome,
        ).inc()

        access_logger.info(
            json.dumps(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "service": SERVICE_NAME,
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "method": request.method,
                    "path": request.path,
                    "route": route,
                    "status_code": response.status_code,
                    "duration_ms": round(duration_s * 1000, 2),
                    "role": _user_role(),
                    "outcome": outcome,
                },
                ensure_ascii=False,
            )
        )
        return response

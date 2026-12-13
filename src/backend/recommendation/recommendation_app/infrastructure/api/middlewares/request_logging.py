"""Middleware de bitácora JSON ADR 005 + W3C traceparent + métricas Prometheus y LLM (ADR 013)."""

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

from recommendation_app.infrastructure.tracing import (
    llm_ms_var,
    llm_tokens_var,
    request_id_var,
    trace_id_var,
    traceparent_var,
)

SERVICE_NAME = "recommendation"
_TRACEPARENT_RE = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_ALL_ZEROS_32 = "0" * 32
_ALL_ZEROS_16 = "0" * 16

METRICS_REGISTRY = CollectorRegistry()
HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total de solicitudes HTTP procesadas por Recommendation Service",
    ["service", "method", "route", "status_code"],
    registry=METRICS_REGISTRY,
)
HTTP_SERVER_DURATION = Histogram(
    "http_server_duration_seconds",
    "Duración de solicitudes HTTP en segundos",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=METRICS_REGISTRY,
)
LLM_REQUEST_DURATION = Histogram(
    "llm_request_duration_seconds",
    "Duración de llamadas al LLM en segundos",
    ["service"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0),
    registry=METRICS_REGISTRY,
)
LLM_TOKENS_TOTAL = Counter(
    "llm_tokens_total",
    "Total de tokens consumidos por el proveedor LLM",
    ["service"],
    registry=METRICS_REGISTRY,
)


def _get_logger() -> logging.Logger:
    logger = logging.getLogger("recommendation.http")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = True
    return logger


def _parse_or_create_traceparent(raw: str | None) -> tuple[str, str]:
    if raw:
        match = _TRACEPARENT_RE.match(raw.strip().lower())
        if match:
            version, trace_id, parent_id, flags = match.groups()
            if version != "ff" and trace_id != _ALL_ZEROS_32 and parent_id != _ALL_ZEROS_16:
                return trace_id, f"00-{trace_id}-{secrets.token_hex(8)}-{flags}"
    trace_id = secrets.token_hex(16)
    return trace_id, f"00-{trace_id}-{secrets.token_hex(8)}-01"


def _outcome_for(status_code: int) -> str:
    if status_code >= 500:
        return "server_error"
    if status_code >= 400:
        return "client_error"
    return "success"


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path == "/metrics":
            return Response(content=generate_latest(METRICS_REGISTRY), media_type=CONTENT_TYPE_LATEST)

        request_id = (request.headers.get("X-Request-ID") or "").strip() or str(uuid.uuid4())
        trace_id, traceparent = _parse_or_create_traceparent(request.headers.get("traceparent"))

        request.state.request_id = request_id
        request.state.trace_id = trace_id
        request.state.traceparent = traceparent

        tok_trace = trace_id_var.set(trace_id)
        tok_req = request_id_var.set(request_id)
        tok_tp = traceparent_var.set(traceparent)
        tok_llm_ms = llm_ms_var.set(0.0)
        tok_llm_tok = llm_tokens_var.set(0)

        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            response.headers["X-Request-ID"] = request_id
            response.headers["traceparent"] = traceparent
            response.headers["X-Response-Time-Ms"] = str(duration_ms)
            return response
        finally:
            duration_s = max(0.0, time.perf_counter() - started)
            duration_ms = round(duration_s * 1000.0, 2)
            llm_ms = float(getattr(request.state, "llm_ms", llm_ms_var.get()) or 0.0)
            llm_tokens = int(getattr(request.state, "llm_tokens", llm_tokens_var.get()) or 0)

            route_obj = request.scope.get("route")
            route_path = getattr(route_obj, "path", request.url.path)

            HTTP_REQUESTS_TOTAL.labels(
                service=SERVICE_NAME,
                method=request.method,
                route=route_path,
                status_code=str(status_code),
            ).inc()
            HTTP_SERVER_DURATION.labels(
                service=SERVICE_NAME,
                method=request.method,
                route=route_path,
            ).observe(duration_s)
            if llm_ms > 0:
                LLM_REQUEST_DURATION.labels(service=SERVICE_NAME).observe(llm_ms / 1000.0)
            if llm_tokens > 0:
                LLM_TOKENS_TOTAL.labels(service=SERVICE_NAME).inc(llm_tokens)

            entry = {
                "timestamp": datetime.now(UTC).isoformat(),
                "level": "ERROR" if status_code >= 500 else ("WARNING" if status_code >= 400 else "INFO"),
                "service": SERVICE_NAME,
                "request_id": request_id,
                "trace_id": trace_id,
                "method": request.method,
                "path": request.url.path,
                "route": route_path,
                "status_code": status_code,
                "duration_ms": duration_ms,
                "llm_ms": round(llm_ms, 2),
                "llm_tokens": llm_tokens,
                "outcome": _outcome_for(status_code),
            }
            _get_logger().info(json.dumps(entry, ensure_ascii=False))

            trace_id_var.reset(tok_trace)
            request_id_var.reset(tok_req)
            traceparent_var.reset(tok_tp)
            llm_ms_var.reset(tok_llm_ms)
            llm_tokens_var.reset(tok_llm_tok)

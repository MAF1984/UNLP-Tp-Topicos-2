"""Identificador de solicitud, log estructurado (ADR 005) y contador de solicitudes por ruta y estado."""

import json
import logging
import time
import uuid

from starlette.requests import Request

logger = logging.getLogger("waiting_room.http")


async def request_context(request: Request, call_next):
    request.state.request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    route = request.scope.get("route")
    label = getattr(route, "name", None) or request.url.path
    request.app.state.metrics.requests.labels(route=label, status=str(response.status_code)).inc()
    logger.info(
        json.dumps(
            {
                "service": "waiting-room",
                "request_id": request.state.request_id,
                "method": request.method,
                "route": label,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        )
    )
    return response

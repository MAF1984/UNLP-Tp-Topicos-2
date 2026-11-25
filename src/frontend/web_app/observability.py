"""X-Request-ID, bitácora JSON de una línea por request y Cache-Control: no-store (ADR 004 y 005)."""

import json
import logging
import re
import sys
import time
import uuid

from flask import Flask, g, request, session

# Misma regla que el API Gateway para aceptar un X-Request-ID entrante.
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
access_logger = logging.getLogger("web_app.access")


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


def _user_role() -> str | None:
    try:
        return session.get("role")
    except Exception:  # la bitácora nunca debe romper la respuesta
        return None


def init_observability(app: Flask) -> None:
    _configure_access_logger()

    @app.before_request
    def _start_request():
        g.started_at = time.perf_counter()
        g.request_id = new_request_id(request.headers.get("X-Request-ID"))

    @app.after_request
    def _finish_request(response):
        request_id = getattr(g, "request_id", None) or str(uuid.uuid4())
        started_at = getattr(g, "started_at", time.perf_counter())
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        access_logger.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "route": request.url_rule.rule if request.url_rule else "unmatched",
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                    "user_role": _user_role(),
                },
                ensure_ascii=False,
            )
        )
        return response

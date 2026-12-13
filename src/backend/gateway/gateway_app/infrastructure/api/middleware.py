import json
import logging
import re
import secrets
import sys
import time
import uuid
from datetime import UTC, datetime

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from gateway_app.application.ports import TokenVerifierPort
from gateway_app.application.rbac_service import RBACService
from gateway_app.domain.auth_models import AuthUnavailableError, InvalidTokenError
from gateway_app.domain.route_policy import (
    RouteMatchStatus,
    RoutePolicy,
    match_route,
)
from gateway_app.infrastructure.api.metrics import record_request_metrics

logger = logging.getLogger("gateway.access")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB


def _validate_or_create_request_id(raw: str | None) -> str:
    if raw and _REQUEST_ID_RE.match(raw):
        return raw
    return str(uuid.uuid4())


def _validate_or_create_traceparent(raw: str | None) -> tuple[str, str]:
    if raw:
        m = _TRACEPARENT_RE.match(raw.strip())
        if m:
            return raw.strip(), m.group(1)
    trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    return f"00-{trace_id}-{span_id}-01", trace_id


def _classify_outcome(status_code: int, *, aborted: bool = False) -> str:
    if aborted:
        return "ABORTED"
    if status_code in (401, 403):
        return "AUTH_FAILED"
    if 200 <= status_code < 400:
        return "OK"
    if 400 <= status_code < 500:
        return "CLIENT_ERROR"
    return "SERVER_ERROR"


class GatewayMiddleware:
    """
    Middleware ASGI puro transversal (ADR 005 & ADR 010):
    1. Timer monotónico (perf_counter) desde el ingreso.
    2. Valida/genera X-Request-ID y traceparent W3C.
    3. Resuelve la ruta en la tabla declarativa (404 / 405 antes de autenticar).
    4. Valida límite de body (1 MiB -> 413).
    5. Valida JWT stateless y RBAC en rutas protegidas (401 / 403 / 503).
    6. Emite exactamente 1 registro JSON sanitizado (lista blanca) en cualquier desenlace.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        route_table: tuple[RoutePolicy, ...],
        token_verifier: TokenVerifierPort,
        rbac_service: RBACService | None = None,
    ) -> None:
        self.app = app
        self._route_table = route_table
        self._token_verifier = token_verifier
        self._rbac = rbac_service or RBACService()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.perf_counter()
        raw_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "/")

        request_id = _validate_or_create_request_id(raw_headers.get("x-request-id"))
        traceparent, trace_id = _validate_or_create_traceparent(raw_headers.get("traceparent"))

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["traceparent"] = traceparent
        state["trace_id"] = trace_id
        state["user_id"] = None
        state["user_role"] = None
        state["route_policy"] = None

        status_code = 500
        auth_ms = 0.0
        route_template: str | None = None
        aborted = False
        error_class: str | None = None
        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                headers = list(message.get("headers", []))
                headers = [
                    (k, v)
                    for k, v in headers
                    if k.lower() not in (b"x-request-id", b"x-response-time-ms", b"traceparent")
                ]
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                headers.append((b"traceparent", traceparent.encode("latin-1")))
                headers.append((b"x-response-time-ms", str(elapsed_ms).encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        async def send_error(
            code_num: int,
            err_code: str,
            err_msg: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            resp = JSONResponse(
                status_code=code_num,
                content={
                    "error": {
                        "code": err_code,
                        "message": err_msg,
                        "request_id": request_id,
                    }
                },
                headers=extra_headers,
            )
            await resp(scope, receive, send_with_headers)

        try:
            # 1. Resolver ruta ANTES de autenticar
            match = match_route(method, path, self._route_table)
            if match.status == RouteMatchStatus.NOT_FOUND:
                await send_error(404, "ROUTE_NOT_FOUND", "Ruta no encontrada.")
                return
            if match.status == RouteMatchStatus.METHOD_NOT_ALLOWED:
                await send_error(
                    405,
                    "METHOD_NOT_ALLOWED",
                    "Método HTTP no permitido.",
                    extra_headers={"Allow": ", ".join(match.allowed_methods)},
                )
                return

            policy = match.policy
            assert policy is not None
            route_template = policy.template
            state["route_policy"] = policy

            # 2. Verificar límite de tamaño por Content-Length si está presente
            content_len = raw_headers.get("content-length")
            if content_len and content_len.isdigit() and int(content_len) > MAX_BODY_BYTES:
                await send_error(413, "PAYLOAD_TOO_LARGE", "El cuerpo supera el límite de 1 MiB.")
                return

            # 3. Autenticación y RBAC (solo rutas protegidas; rutas públicas ignoran Authorization)
            if not policy.public:
                auth_start = time.perf_counter()
                auth_header = raw_headers.get("authorization", "")
                if not auth_header.startswith("Bearer "):
                    auth_ms = round((time.perf_counter() - auth_start) * 1000.0, 2)
                    await send_error(
                        401,
                        "UNAUTHENTICATED",
                        "Token Bearer requerido.",
                        extra_headers={"WWW-Authenticate": "Bearer"},
                    )
                    return

                token = auth_header[7:].strip()
                try:
                    user = await self._token_verifier.verify(token)
                except AuthUnavailableError:
                    auth_ms = round((time.perf_counter() - auth_start) * 1000.0, 2)
                    await send_error(
                        503,
                        "AUTH_UNAVAILABLE",
                        "Servicio de autenticación temporalmente no disponible.",
                    )
                    return
                except InvalidTokenError:
                    auth_ms = round((time.perf_counter() - auth_start) * 1000.0, 2)
                    await send_error(
                        401,
                        "UNAUTHENTICATED",
                        "Token inválido o expirado.",
                        extra_headers={"WWW-Authenticate": "Bearer"},
                    )
                    return

                auth_ms = round((time.perf_counter() - auth_start) * 1000.0, 2)
                state["user_id"] = user.user_id
                state["user_role"] = user.role

                if not self._rbac.is_authorized(user, policy):
                    await send_error(403, "FORBIDDEN_ROLE", "Rol insuficiente para esta operación.")
                    return

            # 4. Envolver receive para detectar corte del cliente y límite real de body
            body_bytes_seen = 0

            async def monitored_receive() -> Message:
                nonlocal aborted, body_bytes_seen
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    aborted = True
                elif msg["type"] == "http.request":
                    body_bytes_seen += len(msg.get("body", b""))
                    if body_bytes_seen > MAX_BODY_BYTES:
                        raise _PayloadTooLargeError()
                return msg

            await self.app(scope, monitored_receive, send_with_headers)

        except _PayloadTooLargeError:
            if not response_started:
                await send_error(413, "PAYLOAD_TOO_LARGE", "El cuerpo supera el límite de 1 MiB.")
        except Exception as exc:  # noqa: BLE001
            error_class = type(exc).__name__
            status_code = 500
            if not response_started:
                await send_error(500, "INTERNAL_ERROR", "Error interno del servidor.")
        finally:
            duration_s = time.perf_counter() - start_time
            duration_ms = round(duration_s * 1000.0, 2)
            outcome = _classify_outcome(status_code, aborted=aborted)
            record_request_metrics(
                service="gateway",
                route=route_template,
                method=method,
                status_code=status_code,
                duration_seconds=duration_s,
                outcome=outcome,
                auth_seconds=(auth_ms / 1000.0) if auth_ms > 0.0 else None,
            )
            log_record: dict[str, object] = {
                "timestamp": datetime.now(UTC).isoformat(),
                "service": "gateway",
                "request_id": request_id,
                "trace_id": trace_id,
                "user_id": state.get("user_id"),
                "role": state.get("user_role"),
                "method": method,
                "path": path,
                "route": route_template,
                "status_code": status_code,
                "duration_ms": duration_ms,
                "auth_ms": auth_ms,
                "outcome": outcome,
            }
            if error_class is not None:
                log_record["error_class"] = error_class
            logger.info(json.dumps(log_record))


class _PayloadTooLargeError(Exception):
    pass

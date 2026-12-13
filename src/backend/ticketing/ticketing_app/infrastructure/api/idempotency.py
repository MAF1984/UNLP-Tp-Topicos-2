"""Envoltorio HTTP de las mutaciones con Idempotency-Key (D6, ADR 002). Sin Redis: todo vive en PostgreSQL."""

import json
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request
from fastapi.responses import JSONResponse

from ticketing_app.application.idempotency import canonical_request_hash
from ticketing_app.application.ports import IdempotencyOutcome, IdempotencyRequest
from ticketing_app.domain.errors import (
    DomainError,
    IdempotencyInProgress,
    IdempotencyKeyRequired,
    IdempotencyKeyReused,
)
from ticketing_app.domain.identity import Identity
from ticketing_app.infrastructure.api.errors import STATUS_BY_CODE

HEADER = "Idempotency-Key"
RELEASES_KEY = frozenset({"ADMISSION_REQUIRED"})
Action = Callable[[IdempotencyRequest | None], Awaitable[tuple[int, dict]]]


def _valid_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        return None


async def run_idempotent(request: Request, identity: Identity, action: Action, *, required: bool) -> JSONResponse:
    """Ejecuta `action` con la semántica de D6.

    - Sin clave: 422 IDEMPOTENCY_KEY_REQUIRED si es obligatoria; si es opcional, se ejecuta sin envoltorio.
    - `begin` en su propia transacción: STARTED procesa; REPLAY devuelve la respuesta almacenada; IN_PROGRESS es
      409 con Retry-After; REUSED (mismo key, otro payload) es 422.
    - El éxito se guarda dentro de la transacción del efecto (la acción completa la clave). Una respuesta 4xx de
      negocio se almacena; un 503, un 5xx o una excepción inesperada LIBERAN la clave para poder reintentarla.
    """
    raw = request.headers.get(HEADER)
    if raw is None and not required:
        status, body = await action(None)
        return JSONResponse(status_code=status, content=body)
    key = _valid_key(raw)
    if key is None:
        raise IdempotencyKeyRequired()

    payload = await request.body()
    ctx = IdempotencyRequest(
        user_id=identity.user_id,
        method=request.method,
        route=request.url.path,
        key=key,
        request_hash=canonical_request_hash(request.method, request.url.path, json.loads(payload) if payload else {}),
    )
    store, now = request.app.state.idempotency_store, request.app.state.clock.now()
    decision = await store.begin(ctx, now)
    if decision.outcome == IdempotencyOutcome.REPLAY:
        return JSONResponse(
            status_code=decision.response_status, content=decision.response_body, headers={"Idempotent-Replay": "true"}
        )
    if decision.outcome == IdempotencyOutcome.IN_PROGRESS:
        raise IdempotencyInProgress(decision.retry_after or 1)
    if decision.outcome == IdempotencyOutcome.REUSED:
        raise IdempotencyKeyReused()

    try:
        status, body = await action(ctx)
    except DomainError as error:
        http_status = STATUS_BY_CODE.get(error.code, 500)
        # 503 y similares no consumen la clave. ADMISSION_REQUIRED tampoco: es un estado del usuario (todavía no fue
        # admitido), no un resultado del pedido, y debe poder reintentarse con la misma clave y un token válido.
        if http_status >= 500 or error.code in RELEASES_KEY:
            await store.release(ctx)
        else:
            request_id = getattr(request.state, "request_id", "")
            error_body = {"code": error.code, "message": str(error), "request_id": request_id}
            await store.complete(ctx, http_status, error_body, now)
        raise
    except Exception:
        await store.release(ctx)
        raise
    return JSONResponse(status_code=status, content=body)

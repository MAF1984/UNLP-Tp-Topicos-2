"""Cuerpo de error uniforme `{"error": {code, message, request_id}}` y mapeo a HTTP."""

import math

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from waiting_room_app.domain.errors import (
    AuthUnavailable,
    EventNotFound,
    ForbiddenRole,
    NotInQueue,
    QueueNotRequired,
    QueueUnavailable,
    TooManyRequests,
    Unauthenticated,
    WaitingRoomError,
)

STATUS = {
    Unauthenticated: 401,
    ForbiddenRole: 403,
    EventNotFound: 404,
    NotInQueue: 404,
    QueueNotRequired: 409,
    TooManyRequests: 429,
    AuthUnavailable: 503,
    QueueUnavailable: 503,
}


def _body(code: str, message: str, request: Request) -> dict:
    return {"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(WaitingRoomError)
    async def business(request: Request, error: WaitingRoomError) -> JSONResponse:
        headers = {}
        if isinstance(error, TooManyRequests):
            headers["Retry-After"] = str(max(1, math.ceil(error.retry_after_ms / 1000)))
        return JSONResponse(
            _body(error.code, error.message, request), status_code=STATUS.get(type(error), 500), headers=headers
        )

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(_body("VALIDATION_ERROR", "Parámetros inválidos.", request), status_code=422)

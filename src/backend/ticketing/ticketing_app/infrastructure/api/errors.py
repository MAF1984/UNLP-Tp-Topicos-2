"""Envelope de error uniforme {code, message, request_id} y mapeo de errores de dominio a HTTP (D13)."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ticketing_app.domain.errors import DomainError

STATUS_BY_CODE = {
    "UNAUTHENTICATED": 401,
    "FORBIDDEN": 403,
    "ADMISSION_REQUIRED": 403,
    "ADMISSION_UNAVAILABLE": 503,
    "IDENTITY_UNAVAILABLE": 503,
    "HOLD_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "EVENT_NOT_FOUND": 404,
    "REFUND_NOT_FOUND": 404,
    "SEAT_NOT_FOUND": 404,
    "ZONE_NOT_FOUND": 404,
    "SEAT_UNAVAILABLE": 409,
    "ZONE_SOLD_OUT": 409,
    "STALE_VERSION": 409,
    "HOLD_EXPIRED": 409,
    "HOLD_HAS_ORDER": 409,
    "HOLD_ALREADY_EXTENDED": 409,
    "EVENT_NOT_ON_SALE": 409,
    "INVALID_TRANSITION": 409,
    "IDEMPOTENCY_IN_PROGRESS": 409,
    "REFUND_ALREADY_ACTIVE": 409,
    "REFUND_WINDOW_CLOSED": 409,
    "REFUND_INVALID_STATE": 409,
    "ORDER_NOT_PAID": 409,
    "LIMIT_EXCEEDED": 422,
    "VALIDATION_ERROR": 422,
    "IF_MATCH_REQUIRED": 422,
    "IDEMPOTENCY_KEY_REQUIRED": 422,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "PAYMENTS_UNAVAILABLE": 503,
}


def error_response(request: Request, status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(
        status_code=status, content={"code": code, "message": message, "request_id": request_id}, headers=headers
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error(request: Request, error: DomainError) -> JSONResponse:
        retry_after = getattr(error, "retry_after", None)  # PaymentsUnavailable e IdempotencyInProgress
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        return error_response(request, STATUS_BY_CODE.get(error.code, 500), error.code, str(error), headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        return error_response(request, 422, "VALIDATION_ERROR", "El request es inválido")

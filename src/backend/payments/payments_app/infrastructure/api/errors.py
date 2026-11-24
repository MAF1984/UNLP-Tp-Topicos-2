"""Envelope de error uniforme {code, message, request_id} y mapeo de errores de dominio a HTTP (D13)."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from payments_app.domain.errors import DomainError

STATUS_BY_CODE = {
    "INVALID_SIGNATURE": 401,
    "PAYMENT_NOT_FOUND": 404,
    "INVALID_TRANSITION": 409,
    "STALE_VERSION": 409,
    "VALIDATION_ERROR": 422,
    "IDEMPOTENCY_KEY_REQUIRED": 422,
    "IDEMPOTENCY_KEY_REUSED": 422,
}


def error_response(request: Request, status: int, code: str, message: str) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(status_code=status, content={"code": code, "message": message, "request_id": request_id})


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error(request: Request, error: DomainError) -> JSONResponse:
        return error_response(request, STATUS_BY_CODE.get(error.code, 500), error.code, str(error))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        # No se devuelve el detalle del cuerpo recibido: podría reflejar datos sensibles (p. ej. un PAN por error).
        return error_response(request, 422, "VALIDATION_ERROR", "El request es inválido")

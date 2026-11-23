"""Envelope de error uniforme {code, message, request_id} del Gateway."""

from app.domain.errors import DomainError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error(request: Request, error: DomainError) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
        return JSONResponse(
            status_code=error.status,
            content={"code": error.code, "message": str(error), "request_id": getattr(request.state, "request_id", "")},
            headers=headers,
        )

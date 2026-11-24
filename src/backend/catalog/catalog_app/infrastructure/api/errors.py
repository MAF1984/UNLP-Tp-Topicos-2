from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from catalog_app.domain.exceptions import (
    AuthUnavailableError,
    CatalogError,
    DuplicateSeatError,
    EventCancelledError,
    EventNotFoundError,
    EventNotPublishableError,
    EventPublishedImmutableFieldsError,
    ForbiddenOwnershipError,
    ForbiddenRoleError,
    InvalidStateTransitionError,
    LayoutImmutableError,
    SeatLimitExceededError,
    SectionAlreadyExistsError,
    SectionNotFoundError,
    SectionNotNumberedError,
    UnauthenticatedError,
    ValidationError,
)

_STATUS_MAP: dict[type[CatalogError], int] = {
    UnauthenticatedError: status.HTTP_401_UNAUTHORIZED,
    ForbiddenRoleError: status.HTTP_403_FORBIDDEN,
    ForbiddenOwnershipError: status.HTTP_403_FORBIDDEN,
    EventNotFoundError: status.HTTP_404_NOT_FOUND,
    SectionNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidStateTransitionError: status.HTTP_409_CONFLICT,
    EventPublishedImmutableFieldsError: status.HTTP_409_CONFLICT,
    EventCancelledError: status.HTTP_409_CONFLICT,
    SectionAlreadyExistsError: status.HTTP_409_CONFLICT,
    DuplicateSeatError: status.HTTP_409_CONFLICT,
    LayoutImmutableError: status.HTTP_409_CONFLICT,
    ValidationError: 422,
    EventNotPublishableError: 422,
    SeatLimitExceededError: 422,
    SectionNotNumberedError: 422,
    AuthUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def _request_id(request: Request) -> str:
    return request.headers.get("X-Request-ID") or "unknown"


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": _request_id(request),
            }
        },
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(CatalogError)
    async def handle_catalog_error(request: Request, exc: CatalogError) -> JSONResponse:
        code_http = _STATUS_MAP.get(type(exc), status.HTTP_400_BAD_REQUEST)
        headers = {"WWW-Authenticate": "Bearer"} if code_http == 401 else None
        return _error_response(
            request,
            status_code=code_http,
            code=exc.code,
            message=exc.message,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=422,
            code="VALIDATION_ERROR",
            message="Datos de entrada inválidos.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        return _error_response(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_ERROR",
            message="Error interno del servidor.",
        )

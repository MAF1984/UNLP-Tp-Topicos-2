"""Páginas de error de ByteTicket: siempre con la marca y el identificador de la solicitud."""

import logging

from flask import Flask, g, render_template
from redis.exceptions import RedisError
from werkzeug.exceptions import HTTPException

from web_app.access import expire_session_response
from web_app.errors import ApiError, friendly_message
from web_app.session_store import RefreshLockTimeout

logger = logging.getLogger(__name__)

_TITLES = {
    403: ("Acceso denegado", "No tenés permiso para ver esta página."),
    404: ("Página no encontrada", "La página que buscás no existe."),
    405: ("Acción no permitida", "Esta página no admite esa acción."),
}


# Errores de transporte hacia el Gateway: la web los presenta como servicio no disponible (HTTP 503).
_TRANSPORT_CODES = frozenset({"UPSTREAM_UNAVAILABLE", "UPSTREAM_TIMEOUT"})
_API_TITLES = {404: "No encontrado", 403: "Acceso denegado", 503: "Servicio no disponible"}


def render_error_page(status: int, title: str, message: str):
    return render_template("error.html", status=status, title=title, message=message), status


def register_error_pages(app: Flask) -> None:
    @app.context_processor
    def _inject_request_id():
        return {"request_id": getattr(g, "request_id", "-")}

    @app.errorhandler(HTTPException)
    def _http_error(exc: HTTPException):
        title, message = _TITLES.get(exc.code or 500, (exc.name, exc.description or ""))
        return render_error_page(exc.code or 500, title, message)

    @app.errorhandler(ApiError)
    def _api_error(exc: ApiError):
        if exc.status == 401:  # el Gateway rechazó el token de la sesión
            return expire_session_response()
        status = 503 if exc.code in _TRANSPORT_CODES else (exc.status if 400 <= exc.status <= 599 else 502)
        title = _API_TITLES.get(status, "No pudimos completar la operación")
        return render_error_page(status, title, friendly_message(exc))

    @app.errorhandler(RefreshLockTimeout)
    def _refresh_lock_timeout(exc: RefreshLockTimeout):
        logger.warning("Contención en renovación de sesión: %s", exc)
        return render_error_page(
            503,
            "Sesión ocupada",
            "Tu sesión está renovando credenciales en este momento. Probá de nuevo en unos instantes.",
        )

    @app.errorhandler(RedisError)
    def _redis_error(exc: RedisError):
        logger.warning("Redis no disponible: %s", exc)
        return render_error_page(
            503,
            "Sesión no disponible",
            "No pudimos acceder a tu sesión en este momento. Probá de nuevo en unos instantes.",
        )

    @app.errorhandler(Exception)
    def _unexpected_error(exc: Exception):
        logger.exception("Error no controlado")
        return render_error_page(500, "Algo salió mal", "Ocurrió un error inesperado. Probá de nuevo más tarde.")

"""Páginas de error de ByteTicket: siempre con la marca y el identificador de la solicitud."""

import logging

from flask import Flask, g, render_template
from werkzeug.exceptions import HTTPException

logger = logging.getLogger(__name__)

_TITLES = {
    403: ("Acceso denegado", "No tenés permiso para ver esta página."),
    404: ("Página no encontrada", "La página que buscás no existe."),
    405: ("Acción no permitida", "Esta página no admite esa acción."),
}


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

    @app.errorhandler(Exception)
    def _unexpected_error(exc: Exception):
        logger.exception("Error no controlado")
        return render_error_page(500, "Algo salió mal", "Ocurrió un error inesperado. Probá de nuevo más tarde.")

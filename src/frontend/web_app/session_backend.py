"""Sesión de servidor en Redis que degrada a 503 (y no a 500) cuando Redis no responde (design, decisión 3)."""

import logging

from flask import Flask, request
from flask.sessions import SessionInterface
from redis.exceptions import RedisError

from web_app.error_pages import render_error_page

SESSION_UNAVAILABLE_KEY = "byteticket.session_unavailable"
_SESSION_UNAVAILABLE = (
    "Sesión no disponible",
    "No pudimos acceder a tu sesión en este momento. Probá de nuevo en unos instantes.",
)
logger = logging.getLogger(__name__)


class ResilientSessionInterface(SessionInterface):
    """Envuelve la interfaz de Flask-Session: ante un error de Redis marca el request como sin sesión."""

    def __init__(self, inner: SessionInterface) -> None:
        self._inner = inner

    def open_session(self, app, request):
        try:
            return self._inner.open_session(app, request)
        except RedisError:
            logger.warning("Redis de sesiones no disponible al abrir la sesión")
            request.environ[SESSION_UNAVAILABLE_KEY] = True
            return self.make_null_session(app)

    def regenerate(self, session) -> None:
        """Rota el identificador de la sesión (se invoca al iniciar sesión)."""
        self._inner.regenerate(session)

    def save_session(self, app, session, response):
        try:
            self._inner.save_session(app, session, response)
        except RedisError:
            # No se oculta el fallo: un login que no pudo guardar la sesión no puede parecer exitoso.
            logger.warning("Redis de sesiones no disponible al guardar la sesión")
            html, status = render_error_page(503, *_SESSION_UNAVAILABLE)
            response.set_data(html)
            response.status_code = status
            response.headers.pop("Location", None)
            response.headers["Content-Type"] = "text/html; charset=utf-8"


def register_session_guard(app: Flask) -> None:
    """Responde 503 a toda página (salvo /health) cuando no se pudo abrir la sesión."""

    @app.before_request
    def _session_guard():
        if request.environ.get(SESSION_UNAVAILABLE_KEY) and request.endpoint != "health.health":
            return render_error_page(503, *_SESSION_UNAVAILABLE)
        return None

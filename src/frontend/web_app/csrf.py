"""Protección CSRF por sesión sin dependencias externas (ADR 015)."""

import hmac
import secrets

from flask import Flask, request, session
from markupsafe import Markup

from web_app.error_pages import render_error_page
from web_app.session_backend import SESSION_UNAVAILABLE_KEY

CSRF_SESSION_KEY = "_csrf_token"
CSRF_FORM_FIELD = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_CSRF_ERROR_TITLE = "Solicitud rechazada"
_CSRF_ERROR_MESSAGE = (
    "No pudimos validar el origen de la solicitud (CSRF_INVALID). Recargá la página e intentá de nuevo."
)


def _session_unavailable() -> bool:
    return bool(request.environ.get(SESSION_UNAVAILABLE_KEY))


def get_csrf_token() -> str:
    """Devuelve el token CSRF de la sesión actual (creándolo si aún no existe)."""
    if _session_unavailable():
        return ""
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def csrf_token_for_header() -> str | None:
    """Token para `hx-headers` solo si hay sesión activa o CSRF ya creado (evita tocar Redis en GET anónimos)."""
    if _session_unavailable():
        return None
    if session.get("role") or session.get(CSRF_SESSION_KEY):
        return get_csrf_token()
    return None


def rotate_csrf_token() -> str:
    """Genera y persiste un token CSRF nuevo (se invoca al iniciar sesión)."""
    token = secrets.token_urlsafe(32)
    session[CSRF_SESSION_KEY] = token
    return token


def csrf_input() -> Markup:
    """Campo HTML oculto listo para incrustar en formularios `<form method=\"post\">`."""
    return Markup('<input type="hidden" name="{}" value="{}">').format(CSRF_FORM_FIELD, get_csrf_token())


def _extract_provided_token() -> str:
    form_token = request.form.get(CSRF_FORM_FIELD)
    if form_token:
        return form_token
    return request.headers.get(CSRF_HEADER_NAME, "")


def init_csrf(app: Flask) -> None:
    """Registra la validación CSRF en toda mutación HTTP y expone los helpers a Jinja2."""

    @app.before_request
    def _verify_csrf():
        if request.method not in UNSAFE_METHODS:
            return None
        expected = session.get(CSRF_SESSION_KEY)
        provided = _extract_provided_token()
        if (
            not isinstance(expected, str)
            or not expected
            or not provided
            or not hmac.compare_digest(expected, provided)
        ):
            return render_error_page(403, _CSRF_ERROR_TITLE, _CSRF_ERROR_MESSAGE)
        return None

    @app.context_processor
    def _inject_csrf():
        return {
            "csrf_token": get_csrf_token,
            "csrf_input": csrf_input,
            "csrf_header_token": csrf_token_for_header,
        }

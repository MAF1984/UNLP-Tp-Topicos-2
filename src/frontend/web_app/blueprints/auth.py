"""Registro, login y logout de ByteTicket (spec web-session-auth)."""

import logging
from urllib.parse import urlsplit

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for

from web_app.access import expire_session_response
from web_app.csrf import rotate_csrf_token
from web_app.deps import get_gateway
from web_app.errors import ApiError, friendly_message
from web_app.session_store import SessionExpired, Tokens, current_sid, current_user

bp = Blueprint("auth", __name__)
logger = logging.getLogger(__name__)

REGISTRATION_ROLES = ("client", "event_owner")
SUPPORTED_ROLES = frozenset({"client", "event_owner", "admin"})
ROLE_LABELS = {"client": "Cliente", "event_owner": "Organizador", "admin": "Administrador"}
HOME = "/"
ADMIN_HOME = "/admin"
_FORM_ERROR_STATUSES = frozenset({401, 403, 409, 422, 429})


def safe_next(value: str | None) -> str | None:
    """Solo se acepta una ruta interna: nunca un esquema, un host ni una barra doble."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    parts = urlsplit(value)
    return None if parts.scheme or parts.netloc else value


def _tokens():
    return current_app.extensions["tokens"]


def _form_error(exc: ApiError) -> str:
    message = friendly_message(exc)
    if exc.status == 429 and exc.retry_after:
        message = f"{message} Probá de nuevo en {exc.retry_after} segundos."
    return message


# --- Registro ---


def _register_page(email: str, role: str, error: str | None, status: int = 200):
    return render_template("register.html", roles=REGISTRATION_ROLES, email=email, role=role, error=error), status


@bp.get("/register")
def register_form():
    return _register_page("", "client", None)


@bp.post("/register")
def register():
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "")
    if role not in REGISTRATION_ROLES:
        return _register_page(email, "client", "Elegí un tipo de cuenta válido.", 422)
    try:
        get_gateway().register(email, password, role)
    except ApiError as exc:
        if exc.status not in _FORM_ERROR_STATUSES:
            raise
        return _register_page(email, role, _form_error(exc), exc.status)
    flash("Cuenta creada. Iniciá sesión.", "success")
    return redirect(url_for("auth.login"))


# --- Login ---


def _active_account() -> dict | None:
    user = current_user()
    return {"email": user.email, "role_label": ROLE_LABELS.get(user.role, user.role)} if user else None


def _login_page(email: str, next_url: str | None, error: str | None, status: int = 200):
    html = render_template(
        "login.html", email=email, next_url=next_url or "", error=error, active=_active_account()
    )
    return html, status


@bp.get("/login")
def login_form():
    # Con una sesión abierta se muestra el formulario (y con qué cuenta se está) para poder cambiar de cuenta.
    return _login_page("", safe_next(request.args.get("next")), None)


@bp.post("/login")
def login():
    gateway = get_gateway()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    next_url = safe_next(request.form.get("next"))
    try:
        pair = gateway.login(email, password)
    except ApiError as exc:
        if exc.status not in _FORM_ERROR_STATUSES:
            raise
        return _login_page(email, next_url, _form_error(exc), exc.status)

    _close_previous_session(gateway)
    # Sesión nueva: se rota el identificador para que no sobreviva uno previo (fijación de sesión).
    session.clear()
    session["pending"] = True  # una sesión vacía no se regenera
    current_app.session_interface.regenerate(session)
    sid = current_sid()
    tokens = Tokens(pair["access_token"], pair["refresh_token"], _now() + int(pair["expires_in"]))
    _tokens().store(sid, tokens)
    try:
        profile = gateway.me()
    except ApiError:
        _discard_session(sid)
        raise
    if profile.get("role") not in SUPPORTED_ROLES:
        _revoke_quietly(gateway, tokens.refresh_token)
        _discard_session(sid)
        return _login_page(email, next_url, "El rol de tu cuenta no está soportado en ByteTicket.", 403)

    session.pop("pending", None)
    session["role"] = profile["role"]
    session["email"] = profile.get("email", email)
    rotate_csrf_token()
    default_dest = ADMIN_HOME if profile["role"] == "admin" else HOME
    return redirect(next_url or default_dest)


def _close_previous_session(gateway) -> None:
    """Al entrar con otra cuenta sobre una sesión abierta se revoca y se borra lo de la cuenta anterior."""
    previous_sid = current_sid()
    if not previous_sid or not session.get("role"):
        return
    previous = _tokens().get(previous_sid)
    if previous is not None:
        _revoke_quietly(gateway, previous.refresh_token)  # todavía con el access token de la sesión anterior
        _tokens().delete(previous_sid)


def _now() -> float:
    return current_app.extensions["clock"]()


def _revoke_quietly(gateway, refresh_token: str) -> None:
    try:
        gateway.logout(refresh_token)
    except (ApiError, SessionExpired):
        logger.warning("No se pudo revocar el refresh token (request %s)", getattr(g, "request_id", "-"))


def _discard_session(sid: str | None) -> None:
    if sid:
        _tokens().delete(sid)
    session.clear()


# --- Logout ---


@bp.post("/logout")
def logout():
    sid = current_sid()
    tokens = _tokens().get(sid) if sid and session.get("role") else None
    if tokens is not None:
        _revoke_quietly(get_gateway(), tokens.refresh_token)
    _discard_session(sid)
    return redirect(HOME)


# --- Sesión vencida ---


@bp.app_errorhandler(SessionExpired)
def session_expired(_exc: SessionExpired):
    return expire_session_response()

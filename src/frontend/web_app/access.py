"""Control de acceso de las páginas: sesión obligatoria y rol requerido (denegación por defecto, ADR 010)."""

from collections.abc import Callable
from functools import wraps

from flask import abort, current_app, flash, redirect, request, session, url_for

from web_app.session_store import current_sid, current_user


def has_valid_session() -> bool:
    sid = current_sid()
    return bool(current_user() and sid and current_app.extensions["tokens"].get(sid) is not None)


def expire_session_response():
    """Destruye la sesión y lleva al login avisando que expiró (con `next` si el request era un GET)."""
    sid = current_sid()
    if sid:
        current_app.extensions["tokens"].delete(sid)
    session.clear()
    flash("Tu sesión expiró. Iniciá sesión de nuevo.", "warning")
    return _login_redirect()


def _login_redirect(next_url: str | None = None):
    if next_url is None and request.method == "GET":
        next_url = request.full_path.rstrip("?")
    return redirect(url_for("auth.login", next=next_url) if next_url else url_for("auth.login"))


def login_required(view=None, *, next_from: Callable[..., str] | None = None):
    """Exige sesión. `next_from(**kwargs)` fija el destino tras el login de los POST (p. ej. el detalle del evento)."""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            if not has_valid_session():
                session.clear()  # rol sin tokens en el servidor: la sesión expiró
                return _login_redirect(next_from(**kwargs) if next_from else None)
            return func(*args, **kwargs)

        return wrapper

    return decorator(view) if view is not None else decorator


def role_required(*roles: str, next_from: Callable[..., str] | None = None):
    def decorator(view):
        @wraps(view)
        @login_required(next_from=next_from)
        def wrapper(*args, **kwargs):
            if current_user().role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorator

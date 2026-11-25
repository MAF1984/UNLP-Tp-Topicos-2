"""Control de acceso de las páginas: sesión obligatoria y rol requerido (denegación por defecto, ADR 010)."""

from functools import wraps

from flask import abort, current_app, redirect, request, session, url_for

from web_app.session_store import current_sid, current_user


def _login_redirect():
    if request.method == "GET":
        destino = request.full_path.rstrip("?")
        return redirect(url_for("auth.login", next=destino))
    return redirect(url_for("auth.login"))


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        sid = current_sid()
        if current_user() is None or not sid or current_app.extensions["tokens"].get(sid) is None:
            session.clear()  # rol sin tokens en el servidor: la sesión expiró
            return _login_redirect()
        return view(*args, **kwargs)

    return wrapper


def role_required(*roles: str):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if current_user().role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorator

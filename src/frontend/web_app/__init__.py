"""ByteTicket: demo web de la Etapa I (Flask + HTMX) que consume solo el API Gateway."""

import time
from datetime import timedelta

import redis
from flask import Flask, current_app, g, session
from flask_session import Session

from web_app.blueprints import admin, auth, events, health, owner, purchase, waiting_room
from web_app.config import Settings
from web_app.csrf import init_csrf
from web_app.error_pages import register_error_pages
from web_app.formatting import format_countdown, format_money, format_utc
from web_app.gateway_client import CallContext, HttpxGatewayClient
from web_app.observability import init_observability
from web_app.session_backend import ResilientSessionInterface, register_session_guard
from web_app.session_store import TokenManager, current_sid, current_user

REDIS_TIMEOUT_S = 2


def _call_context() -> CallContext:
    """Identidad de la llamada al Gateway: el X-Request-ID del request y el access token de la sesión."""
    token = None
    # Solo se consulta el almacén de tokens si la sesión ya tiene identidad (o está iniciando sesión): un visitante
    # anónimo no toca Redis para ver páginas públicas.
    if session.get("role") or session.get("pending"):
        token = current_app.extensions["tokens"].access_token(current_sid())
    return CallContext(getattr(g, "request_id", "-"), token, getattr(g, "traceparent", None))


def create_app(overrides: dict | None = None) -> Flask:
    """Crea la app. `overrides` reemplaza variables de entorno; `SESSION_REDIS` admite un cliente ya armado."""
    overrides = dict(overrides or {})
    settings = Settings.load(overrides)
    redis_client = overrides.get("SESSION_REDIS") or redis.from_url(
        settings.session_redis_url,
        socket_connect_timeout=REDIS_TIMEOUT_S,
        socket_timeout=REDIS_TIMEOUT_S,
    )

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.secret_key,
        GATEWAY_URL=settings.gateway_url,
        GATEWAY_TIMEOUT_S=settings.gateway_timeout_s,
        TESTING=bool(overrides.get("TESTING", False)),
        SESSION_TYPE="redis",
        SESSION_REDIS=redis_client,
        SESSION_KEY_PREFIX=settings.session_key_prefix,
        SESSION_PERMANENT=True,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=settings.session_lifetime_hours),
        SESSION_COOKIE_NAME="byteticket_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.session_cookie_secure,
    )

    app.extensions["call_context"] = _call_context
    app.extensions["gateway"] = overrides.get("GATEWAY") or HttpxGatewayClient(
        settings.gateway_url, settings.gateway_timeout_s, _call_context
    )

    app.extensions["clock"] = overrides.get("CLOCK") or time.time
    app.extensions["tokens"] = TokenManager(
        redis_client,
        f"{settings.session_key_prefix}tokens:",
        settings.session_lifetime_hours * 3600,
        lambda: app.extensions["gateway"],
        clock=app.extensions["clock"],
        lock_ttl_s=settings.refresh_lock_ttl_s,
        lock_wait_s=settings.refresh_lock_wait_s,
    )

    Session(app)
    app.session_interface = ResilientSessionInterface(app.session_interface)

    init_observability(app)  # primero: el guard de sesión necesita g.request_id
    register_session_guard(app)
    init_csrf(app)
    register_error_pages(app)
    app.context_processor(lambda: {"current_user": current_user(), "role_labels": auth.ROLE_LABELS})
    app.register_blueprint(health.bp)
    app.jinja_env.filters.update(money=format_money, utc=format_utc, countdown=format_countdown)
    app.register_blueprint(auth.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(events.bp)
    app.register_blueprint(purchase.bp)
    app.register_blueprint(owner.bp)
    app.register_blueprint(waiting_room.bp)
    return app

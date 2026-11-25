"""ByteTicket: demo web de la Etapa I (Flask + HTMX) que consume solo el API Gateway."""

from datetime import timedelta

import redis
from flask import Flask, g, session
from flask_session import Session

from web_app.blueprints import health
from web_app.config import Settings
from web_app.error_pages import register_error_pages
from web_app.gateway_client import CallContext, HttpxGatewayClient
from web_app.observability import init_observability
from web_app.session_backend import ResilientSessionInterface, register_session_guard

REDIS_TIMEOUT_S = 2


def _call_context() -> CallContext:
    """Identidad de la llamada al Gateway: el X-Request-ID del request y el access token de la sesión."""
    return CallContext(getattr(g, "request_id", "-"), session.get("access_token"))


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

    Session(app)
    app.session_interface = ResilientSessionInterface(app.session_interface)

    init_observability(app)  # primero: el guard de sesión necesita g.request_id
    register_session_guard(app)
    register_error_pages(app)
    app.register_blueprint(health.bp)
    return app

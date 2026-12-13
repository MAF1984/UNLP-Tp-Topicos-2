"""Fixtures compartidas: la app con un Redis falso y un capturador de la bitácora de acceso."""

import logging
import secrets
import time

import fakeredis
import pytest
from flask.testing import FlaskClient

from tests.fakes import FakeGateway
from web_app import create_app
from web_app.csrf import CSRF_FORM_FIELD, CSRF_HEADER_NAME, CSRF_SESSION_KEY, UNSAFE_METHODS
from web_app.session_store import Tokens


@pytest.fixture
def base_settings():
    return {"WEB_SECRET_KEY": "clave-de-prueba", "GATEWAY_URL": "http://gateway.test"}


@pytest.fixture
def redis_client():
    return fakeredis.FakeStrictRedis()


@pytest.fixture
def fake_gateway():
    return FakeGateway()


@pytest.fixture
def app(base_settings, redis_client, fake_gateway):
    application = create_app({**base_settings, "SESSION_REDIS": redis_client, "GATEWAY": fake_gateway, "TESTING": True})
    application.test_client_class = _CsrfTestClient
    return application


class _CsrfTestClient(FlaskClient):
    """Cliente de pruebas que inyecta el token CSRF real de la sesión en mutaciones sin apagar el middleware."""

    def open(self, *args, **kwargs):
        method = str(kwargs.get("method", "GET")).upper()
        if method in UNSAFE_METHODS and not self._has_explicit_csrf(kwargs):
            with self.session_transaction() as sess:
                token = sess.get(CSRF_SESSION_KEY)
                if not token:
                    token = secrets.token_urlsafe(32)
                    sess[CSRF_SESSION_KEY] = token
            headers = dict(kwargs.get("headers") or {})
            headers[CSRF_HEADER_NAME] = token
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)

    @staticmethod
    def _has_explicit_csrf(kwargs: dict) -> bool:
        headers = kwargs.get("headers") or {}
        if any(str(k).lower() == CSRF_HEADER_NAME.lower() for k in headers):
            return True
        data = kwargs.get("data")
        return isinstance(data, dict) and CSRF_FORM_FIELD in data


@pytest.fixture
def client(app):
    return app.test_client()


class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@pytest.fixture
def access_log():
    """Líneas de la bitácora de acceso emitidas durante el test."""
    handler = _ListHandler()
    logger = logging.getLogger("web_app.access")
    logger.addHandler(handler)
    yield handler.lines
    logger.removeHandler(handler)


@pytest.fixture
def sign_in(app):
    """Deja a `client` con una sesión iniciada (rol, email y tokens vigentes) sin pasar por el login."""

    def _sign_in(client, role="client", email="persona@ejemplo.com", expires_in=900, access="acceso-1", refresh="refresco-1"):
        with client.session_transaction() as sess:
            sess["role"] = role
            sess["email"] = email
            sid = sess.sid
        app.extensions["tokens"].store(sid, Tokens(access, refresh, time.time() + expires_in))
        return sid

    return _sign_in

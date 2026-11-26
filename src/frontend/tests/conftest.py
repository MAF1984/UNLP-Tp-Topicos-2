"""Fixtures compartidas: la app con un Redis falso y un capturador de la bitácora de acceso."""

import logging
import time

import fakeredis
import pytest

from tests.fakes import FakeGateway
from web_app import create_app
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
    return create_app({**base_settings, "SESSION_REDIS": redis_client, "GATEWAY": fake_gateway, "TESTING": True})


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

"""Fixtures compartidas: la app con un Redis falso y un capturador de la bitácora de acceso."""

import logging

import fakeredis
import pytest

from web_app import create_app


@pytest.fixture
def base_settings():
    return {"WEB_SECRET_KEY": "clave-de-prueba", "GATEWAY_URL": "http://gateway.test"}


@pytest.fixture
def redis_client():
    return fakeredis.FakeStrictRedis()


@pytest.fixture
def app(base_settings, redis_client):
    return create_app({**base_settings, "SESSION_REDIS": redis_client, "TESTING": True})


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

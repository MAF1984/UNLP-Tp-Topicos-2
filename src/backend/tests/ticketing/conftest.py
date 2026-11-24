"""Arnés de pruebas de Ticketing (D14): PostgreSQL real, motor async y fábrica de app con fakes."""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.shared import pg_harness

SERVICE = "ticketing"


@pytest.fixture(scope="session")
def test_db_url() -> str:
    return pg_harness.prepare_test_database(SERVICE)


@pytest_asyncio.fixture
async def engine(test_db_url: str):
    """Motor async con pool de 50 sobre ticketera_test; tablas del servicio vacías antes y después de cada test."""
    eng = pg_harness.make_engine(test_db_url, SERVICE)
    await pg_harness.truncate_service_tables(eng, SERVICE)
    try:
        yield eng
    finally:
        await pg_harness.truncate_service_tables(eng, SERVICE)
        await eng.dispose()


@pytest.fixture
def clock():
    from tests.ticketing.fakes_ticketing import FakeClock

    return FakeClock()


@pytest.fixture
def make_app(clock, engine):
    """Fábrica de app con FakeClock y el motor de pruebas; acepta overrides."""

    def _make(**overrides):
        from tests.ticketing.support_ticketing import USER_A
        from ticketing_app.infrastructure.adapters.identity_fake import FakeIdentityAdapter
        from ticketing_app.main import create_app

        return create_app(**{"clock": clock, "engine": engine, "identity": FakeIdentityAdapter(user_id=USER_A), **overrides})

    return _make


@pytest_asyncio.fixture
async def client(make_app):
    app = make_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        c.app = app
        yield c

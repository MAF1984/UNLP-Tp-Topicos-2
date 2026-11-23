"""Arnés de pruebas compartido (D14): PostgreSQL real, motor async, fábrica de app con fakes.

Se ejecuta dentro del contenedor de cada servicio (SERVICE_NAME=ticketing|payments) con los tests
montados en /app/tests. Fuera de ese entorno (ej. el CI del gateway) los fixtures de BD se omiten.
"""

import os
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# --- Qué archivos de test colecta cada entorno -------------------------------------------------------------
# Los tests de gateway, ticketing y payments conviven en este directorio y cada entorno tiene dependencias y un
# paquete `app` distintos. Un `skipif` no alcanza: el ImportError ocurre al colectar, antes de poder omitir.
#   - sin SERVICE_NAME (CI del gateway, pytest en la raíz) o SERVICE_NAME=gateway: solo los tests del gateway
#     (test_health.py y test_gateway_*.py).
#   - SERVICE_NAME=ticketing | payments: sus propios tests y los compartidos, nunca los del gateway.
GATEWAY_TESTS = {"test_health.py"}
GATEWAY_PREFIX = "test_gateway_"
SHARED_TESTS = {"test_harness_smoke.py"}
PAYMENTS_PREFIX = "test_payments_"


def _ignored_for(service: str | None, names: list[str]) -> list[str]:
    ignored = []
    for name in names:
        if name in GATEWAY_TESTS or name.startswith(GATEWAY_PREFIX):
            wanted = service in (None, "gateway")
        elif name in SHARED_TESTS:
            wanted = service is not None
        elif name.startswith(PAYMENTS_PREFIX):
            wanted = service == "payments"
        else:  # el resto de los tests son de Ticketing
            wanted = service == "ticketing"
        if not wanted:
            ignored.append(name)
    return ignored


collect_ignore_glob = _ignored_for(
    os.getenv("SERVICE_NAME"), sorted(p.name for p in Path(__file__).parent.glob("test_*.py"))
)

TEST_DB_NAME = "ticketera_test"
POOL_SIZE = 50  # por debajo de max_connections (100) de PostgreSQL (ver Risks de design.md)


def _service() -> str:
    service = os.getenv("SERVICE_NAME")
    admin_url = os.getenv("TEST_ADMIN_URL")
    if not service or not admin_url:
        pytest.skip("Requiere SERVICE_NAME y TEST_ADMIN_URL (ejecutar en el contenedor del servicio)")
    return service


def _swap_database(url: str, database: str) -> str:
    return url.rsplit("/", 1)[0] + "/" + database


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Crea (si falta) la base ticketera_test, el esquema del servicio y aplica las migraciones Alembic."""
    import asyncio

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    service = _service()
    admin_url = os.environ["TEST_ADMIN_URL"]
    test_url = _swap_database(admin_url, TEST_DB_NAME)

    async def prepare() -> None:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        async with admin.connect() as conn:
            exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": TEST_DB_NAME})
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
        await admin.dispose()
        engine = create_async_engine(test_url, isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{service}"'))
        await engine.dispose()

    asyncio.run(prepare())

    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "alembic"))
    previous = os.environ.get("ALEMBIC_URL")
    os.environ["ALEMBIC_URL"] = test_url
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_URL", None)
        else:
            os.environ["ALEMBIC_URL"] = previous
    return test_url


async def _truncate_service_tables(engine, schema: str) -> None:
    from sqlalchemy import text

    async with engine.begin() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = :s AND tablename <> 'alembic_version'"),
            {"s": schema},
        )
        tables = [f'"{schema}"."{r[0]}"' for r in rows]
        if tables:
            await conn.execute(text("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE"))


@pytest_asyncio.fixture
async def engine(test_db_url: str):
    """Motor async con pool de 50 sobre ticketera_test; tablas del servicio vacías antes y después de cada test."""
    from sqlalchemy.ext.asyncio import create_async_engine

    schema = _service()
    eng = create_async_engine(
        test_db_url,
        pool_size=POOL_SIZE,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema}},  # SQL sin calificar apunta al esquema del servicio
    )
    await _truncate_service_tables(eng, schema)
    try:
        yield eng
    finally:
        await _truncate_service_tables(eng, schema)
        await eng.dispose()


@pytest.fixture
def clock():
    from tests.fakes import FakeClock

    return FakeClock()


@pytest.fixture
def make_app(clock, engine):
    """Fábrica de app con FakeClock y, en Ticketing, FakeIdentityAdapter y el motor de pruebas; acepta overrides."""
    service = _service()

    def _make(**overrides):
        from main import create_app

        kwargs = {"clock": clock}
        if service == "ticketing":
            from app.infrastructure.adapters.identity_fake import FakeIdentityAdapter
            from tests.support_ticketing import USER_A

            kwargs["identity"] = FakeIdentityAdapter(user_id=USER_A)  # el usuario A de los tests
            kwargs["engine"] = engine
        else:
            kwargs["engine"] = engine
        kwargs.update(overrides)
        return create_app(**kwargs)

    return _make


@pytest_asyncio.fixture
async def client(make_app):
    app = make_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        c.app = app
        yield c

"""Prueba de humo del arnés (tarea 1.5): PostgreSQL real, migraciones, fakes inyectados."""

import os

import pytest
from sqlalchemy import text

from tests.shared.pg_harness import service_root


def _alembic_head() -> str:
    """Última revisión de las migraciones del servicio, leída de Alembic (no se escribe a mano)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = service_root("ticketing")
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@pytest.mark.asyncio
async def test_select_1_en_base_de_pruebas(engine):
    """
    GIVEN el arnés con la base ticketera_test migrada
    WHEN se ejecuta SELECT 1 con el motor async
    THEN responde 1, apunta a ticketera_test y el pool es de 50
    """
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT 1")) == 1
        assert await conn.scalar(text("SELECT current_database()")) == "ticketera_test"
        # La tabla de versiones de Alembic vive en el esquema propio del servicio
        version = await conn.scalar(text(f'SELECT version_num FROM "{os.environ["SERVICE_NAME"]}".alembic_version'))
        assert version == _alembic_head()
    assert engine.pool.size() == 50


@pytest.mark.asyncio
async def test_app_factory_inyecta_fakes(client, clock):
    """
    GIVEN la fábrica de app con FakeClock (y FakeIdentityAdapter en Ticketing)
    WHEN se invoca GET /health
    THEN la app usa los fakes inyectados y el middleware agrega X-Request-ID
    """
    assert client.app.state.clock is clock
    if os.environ["SERVICE_NAME"] == "ticketing":
        from ticketing_app.infrastructure.adapters.identity_fake import FakeIdentityAdapter

        assert isinstance(client.app.state.identity, FakeIdentityAdapter)
    response = await client.get("/health")
    assert "x-request-id" in response.headers

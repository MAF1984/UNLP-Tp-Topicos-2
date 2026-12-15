import asyncio
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from shared.isolation import redirect_to_test_database

# Antes de importar cualquier módulo de prueba: varios leen las URL al importarse
redirect_to_test_database(os.environ)

ROOT = Path(__file__).resolve().parents[3]
# (servicio, variable con la URL de migración) de los que no preparan su base en su propio conftest
_APP_SERVICES = (
    ("identity", "DATABASE_MIGRATION_URL"),
    ("catalog", "CATALOG_DATABASE_MIGRATION_URL"),
    ("recommendation", "RECO_DATABASE_MIGRATION_URL"),
)


async def _create_test_database(admin_url: str, name: str) -> None:
    import asyncpg

    server = admin_url.replace("+asyncpg", "").rsplit("/", 1)[0]
    conn = await asyncpg.connect(f"{server}/postgres")
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    conn = await asyncpg.connect(f"{server}/{name}")
    try:  # mismos esquemas, extensiones y permisos que la base de la aplicación (scripts idempotentes)
        for script in sorted((ROOT / "docker" / "init-db").glob("*.sql")):
            await conn.execute(script.read_text(encoding="utf-8"))
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def _base_de_pruebas():
    """En el `test-runner` las URL apuntan a `ticketera_test`: se crea y migra una vez. En CI no hace nada."""
    urls = [os.getenv(var, "") for _, var in _APP_SERVICES]
    if not all(url.endswith("/ticketera_test") for url in urls):
        return
    asyncio.run(_create_test_database(urls[0], "ticketera_test"))
    for service, _ in _APP_SERVICES:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "src/backend" / service,
                       check=True)


def _postgres_reachable() -> bool:
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = int(os.getenv("POSTGRES_PORT", "5432"))
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def pytest_collection_modifyitems(config, items):
    require_integration = os.getenv("REQUIRE_INTEGRATION", "0") == "1"
    if require_integration or _postgres_reachable():
        return
    skip_marker = pytest.mark.skip(
        reason="PostgreSQL no disponible en local (fijar REQUIRE_INTEGRATION=1 para exigir)"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip_marker)

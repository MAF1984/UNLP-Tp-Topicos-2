"""Arnés de PostgreSQL real compartido por Ticketing y Payments (D14): base `ticketera_test` y migraciones del servicio.

Cada servicio define sus fixtures en su propio `conftest.py` y llama a estas funciones con su nombre. La URL de
administración sale de `TEST_ADMIN_URL` o, si falta, de las variables `POSTGRES_*` (el CI las define). Sin ninguna de
las dos, los tests que necesitan base se omiten.
"""

import asyncio
import os
from pathlib import Path

import pytest

TEST_DB_NAME = "ticketera_test"
POOL_SIZE = 50  # por debajo de max_connections (100) de PostgreSQL (ver Risks de design.md)
BACKEND = Path(__file__).resolve().parents[2]  # src/backend en el repo; /app dentro de la imagen del servicio


def service_root(service: str) -> Path:
    """Carpeta del servicio con `alembic.ini`: src/backend/<servicio> en el repo, /app dentro de su imagen."""
    for candidate in (BACKEND / service, BACKEND):
        if (candidate / "alembic.ini").exists():
            return candidate
    raise FileNotFoundError(f"no se encontró alembic.ini de {service}")


def admin_url() -> str:
    """URL de un superusuario de PostgreSQL, o skip si el entorno no tiene base."""
    url = os.getenv("TEST_ADMIN_URL")
    if url:
        return url
    host, password = os.getenv("POSTGRES_HOST"), os.getenv("POSTGRES_PASSWORD")
    if not host or not password:
        pytest.skip("Requiere TEST_ADMIN_URL o POSTGRES_HOST/POSTGRES_PASSWORD (PostgreSQL real)")
    user, port = os.getenv("POSTGRES_USER", "admin"), os.getenv("POSTGRES_PORT", "5432")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/postgres"


def swap_database(url: str, database: str) -> str:
    return url.rsplit("/", 1)[0] + "/" + database


def prepare_test_database(service: str) -> str:
    """Crea (si falta) ticketera_test y aplica las migraciones del servicio; el esquema lo crea su `alembic/env.py`."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = admin_url()
    test_url = swap_database(url, TEST_DB_NAME)

    async def create_database() -> None:
        admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
        async with admin.connect() as conn:
            exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": TEST_DB_NAME})
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
        await admin.dispose()

    asyncio.run(create_database())

    root = service_root(service)
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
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


async def truncate_service_tables(engine, schema: str) -> None:
    from sqlalchemy import text

    async with engine.begin() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = :s AND tablename <> 'alembic_version'"),
            {"s": schema},
        )
        tables = [f'"{schema}"."{r[0]}"' for r in rows]
        if tables:
            await conn.execute(text("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE"))


def make_engine(test_url: str, schema: str):
    from sqlalchemy.ext.asyncio import create_async_engine

    return create_async_engine(
        test_url,
        pool_size=POOL_SIZE,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema}},  # SQL sin calificar apunta al esquema del servicio
    )


def migrate_into_fresh_database(service: str) -> tuple[str, bool]:
    """Migra el servicio a una base nueva y vacía (sin ningún esquema creado de antemano) y la borra al terminar.

    Devuelve la revisión de `<servicio>.alembic_version` y si el esquema existe: prueba que `alembic/env.py`
    crea su propio esquema y deja la tabla de versiones dentro de él.
    """
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = admin_url()
    name = f"ticketera_envtest_{service}"
    fresh_url = swap_database(url, name)

    async def admin(sql: str) -> None:
        engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            await conn.execute(text(sql))
        await engine.dispose()

    async def inspect() -> tuple[str, bool]:
        engine = create_async_engine(fresh_url)
        async with engine.connect() as conn:
            version = await conn.scalar(text(f'SELECT version_num FROM "{service}".alembic_version'))
            schema = await conn.scalar(text("SELECT 1 FROM pg_namespace WHERE nspname = :n"), {"n": service})
        await engine.dispose()
        return version, bool(schema)

    asyncio.run(admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    asyncio.run(admin(f'CREATE DATABASE "{name}"'))
    root = service_root(service)
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    previous = os.environ.get("ALEMBIC_URL")
    os.environ["ALEMBIC_URL"] = fresh_url
    try:
        command.upgrade(cfg, "head")
        return asyncio.run(inspect())
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_URL", None)
        else:
            os.environ["ALEMBIC_URL"] = previous
        asyncio.run(admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))

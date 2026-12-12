"""Entorno Alembic async para Recommendation Service (esquema reco, ADR 001)."""

import asyncio
import os

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA = "reco"

config = context.config
target_metadata = None


def _url() -> str:
    url = (
        os.getenv("ALEMBIC_URL")
        or os.getenv("RECO_DATABASE_MIGRATION_URL")
        or os.getenv("RECO_DATABASE_URL")
        or os.getenv("DATABASE_MIGRATION_URL")
        or os.getenv("DATABASE_URL")
    )
    if not url:
        raise RuntimeError(
            "Definir RECO_DATABASE_MIGRATION_URL, RECO_DATABASE_URL o DATABASE_URL para ejecutar migraciones"
        )
    return url


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table="alembic_version",
        version_table_schema=SCHEMA,
        include_schemas=False,
    )


def _run_migrations(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        exists = await connection.scalar(text("SELECT 1 FROM pg_namespace WHERE nspname = :n"), {"n": SCHEMA})
        if not exists:
            await connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
            await connection.commit()
        await connection.execute(text(f"SET search_path TO {SCHEMA}"))
        await connection.commit()
        await connection.run_sync(_run_migrations)
        # Asegura permisos del rol operativo reco_svc sobre tablas creadas por el rol de migraciones (admin)
        await connection.execute(
            text(
                "DO $$ BEGIN "
                "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'reco_svc') THEN "
                "GRANT USAGE ON SCHEMA reco TO reco_svc; "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA reco TO reco_svc; "
                "END IF; END $$;"
            )
        )
        await connection.commit()
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(_run_async())


if context.is_offline_mode():
    raise RuntimeError("Solo se soportan migraciones online (async)")
run_migrations_online()

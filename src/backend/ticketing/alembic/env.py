"""Entorno Alembic async. La tabla de versiones vive en el esquema propio del servicio (ADR 001)."""

import asyncio
import os

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA = "ticketing"

config = context.config
target_metadata = None  # Los modelos SQLModel se registran en tareas posteriores


def _url() -> str:
    url = os.getenv("ALEMBIC_URL") or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("Definir DATABASE_URL (o ALEMBIC_URL) para ejecutar migraciones")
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
        await connection.execute(text(f"SET search_path TO {SCHEMA}"))
        await connection.commit()
        await connection.run_sync(_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(_run_async())


if context.is_offline_mode():
    raise RuntimeError("Solo se soportan migraciones online (async)")
run_migrations_online()

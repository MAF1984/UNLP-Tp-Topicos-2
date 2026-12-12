import asyncio

import pytest_asyncio
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _migration_url, _run_alembic
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def session_factory():
    res = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res.returncode == 0, res.stderr
    admin = create_async_engine(_migration_url())
    async with admin.begin() as conn:  # catalog_svc no puede borrar: se limpia con el rol administrador
        await conn.execute(text("DELETE FROM catalog.outbox"))
    await admin.dispose()
    engine = create_async_engine(_catalog_svc_url())
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()

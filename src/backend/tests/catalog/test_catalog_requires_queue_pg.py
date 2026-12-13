"""`requires_queue` con PostgreSQL real: migración 0004 reversible y persistencia por el repositorio."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _migration_url, _run_alembic
from catalog_app.application.event_service import EventService
from catalog_app.domain.entities import Actor, Role, VenueData
from catalog_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresEventRepository,
    PostgresOutboxRepository,
    PostgresSectionRepository,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration


async def _column():
    engine = create_async_engine(_migration_url())
    try:
        async with engine.connect() as conn:
            return (
                await conn.execute(
                    text(
                        "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
                        "WHERE table_schema = 'catalog' AND table_name = 'events' AND column_name = 'requires_queue'"
                    )
                )
            ).first()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_la_migracion_agrega_la_columna_con_false_por_defecto_y_es_reversible():
    assert (await asyncio.to_thread(_run_alembic, "upgrade", "head")).returncode == 0
    data_type, nullable, default = await _column()
    assert (data_type, nullable) == ("boolean", "NO") and "false" in default

    assert (await asyncio.to_thread(_run_alembic, "downgrade", "0002_outbox_relay_columns")).returncode == 0
    assert await _column() is None

    assert (await asyncio.to_thread(_run_alembic, "upgrade", "head")).returncode == 0
    assert await _column() is not None


@pytest.mark.asyncio
async def test_el_repositorio_persiste_y_lee_requires_queue():
    assert (await asyncio.to_thread(_run_alembic, "upgrade", "head")).returncode == 0
    engine = create_async_engine(_catalog_svc_url())
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts = datetime.now(UTC) + timedelta(days=10)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            svc = EventService(
                event_repo=PostgresEventRepository(session), section_repo=PostgresSectionRepository(session),
                audit_log=PostgresAuditLogRepository(session), outbox=PostgresOutboxRepository(session),
            )
            event = await svc.create_event(
                actor=owner, title="RQ PG", description="d", category="music", starts_at=starts,
                ends_at=starts + timedelta(hours=3), venue=VenueData(name="E", address="A", city="La Plata"),
                requires_queue=True,
            )
            await svc.update_event(actor=owner, event_id=event.id, requires_queue=False)
            again = await svc.get_event(event_id=event.id, actor=owner)
            await session.commit()
        assert event.requires_queue is True and again.requires_queue is False
    finally:
        await engine.dispose()
        admin = create_async_engine(_migration_url())
        async with admin.begin() as conn:
            await conn.execute(text("DELETE FROM catalog.events WHERE title = 'RQ PG'"))
        await admin.dispose()

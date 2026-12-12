import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.domain.entities import (
    Actor,
    Role,
    RowSpec,
    SectionType,
    VenueData,
)
from catalog_app.domain.exceptions import (
    LayoutImmutableError,
    SectionAlreadyExistsError,
)
from catalog_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresEventRepository,
    PostgresOutboxRepository,
    PostgresSectionRepository,
)
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _migration_url() -> str:
    return os.getenv(
        "CATALOG_DATABASE_MIGRATION_URL",
        os.getenv(
            "DATABASE_MIGRATION_URL",
            "postgresql+asyncpg://admin:secret_password@localhost:5432/ticketera_db",
        ),
    )


def _catalog_svc_url() -> str:
    return os.getenv(
        "CATALOG_DATABASE_URL",
        "postgresql+asyncpg://catalog_svc:catalog_svc_pass@localhost:5432/ticketera_db",
    )


def _identity_svc_url() -> str:
    return os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://identity_svc:identity_svc_pass@localhost:5432/ticketera_db",
    )


def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    catalog_dir = Path("src/backend/catalog").resolve()
    env = {**os.environ, "CATALOG_DATABASE_MIGRATION_URL": _migration_url()}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=catalog_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_alembic_upgrade_downgrade_isolation_and_audit_append_only():
    res_up = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res_up.returncode == 0, res_up.stderr

    # Verificar downgrade base y re-upgrade head en un esquema limpio/aislado
    res_down = await asyncio.to_thread(_run_alembic, "downgrade", "base")
    assert res_down.returncode == 0, res_down.stderr

    res_reup = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res_reup.returncode == 0, res_reup.stderr

    engine = create_async_engine(_catalog_svc_url())
    try:
        # 1. audit_log es append-only para catalog_svc (INSERT OK, UPDATE/DELETE prohibidos)
        entry_id = uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO catalog.audit_log "
                    "(id, action, resource_type, resource_id) "
                    "VALUES (:id, 'TEST_ACTION', 'event', 'ev-1')"
                ),
                {"id": entry_id},
            )

        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE catalog.audit_log SET action = 'TAMPERED' WHERE id = :id"),
                    {"id": entry_id},
                )

        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM catalog.audit_log WHERE id = :id"),
                    {"id": entry_id},
                )

        # 2. Aislamiento: catalog_svc NO puede crear en public ni leer identity.users
        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(text("CREATE TABLE public.forbidden_probe (id int)"))

        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(text("SELECT 1 FROM identity.users LIMIT 1"))
    finally:
        await engine.dispose()

    # 3. Aislamiento bidireccional: si existe identity_svc, NO puede leer catalog.events
    id_engine = create_async_engine(_identity_svc_url())
    try:
        with pytest.raises(ProgrammingError):
            async with id_engine.begin() as conn:
                await conn.execute(text("SELECT 1 FROM catalog.events LIMIT 1"))
    except Exception as exc:
        # Si identity_svc aún no fue creado en una BD exclusiva de catalog, omitir solo ese check
        if "identity_svc" not in str(exc) and "password authentication failed" not in str(exc):
            raise
    finally:
        await id_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_mixed_inventory_constraints_outbox_and_concurrency():
    res_up = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res_up.returncode == 0, res_up.stderr

    engine = create_async_engine(_catalog_svc_url())
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    unique_tag = uuid4().hex[:8]
    starts = datetime.now(UTC) + timedelta(days=10)

    try:
        async with session_factory() as session:
            ev_svc = EventService(
                event_repo=PostgresEventRepository(session),
                section_repo=PostgresSectionRepository(session),
                audit_log=PostgresAuditLogRepository(session),
                outbox=PostgresOutboxRepository(session),
            )
            inv_svc = InventoryService(
                event_repo=PostgresEventRepository(session),
                section_repo=PostgresSectionRepository(session),
                audit_log=PostgresAuditLogRepository(session),
                outbox=PostgresOutboxRepository(session),
            )
            event = await ev_svc.create_event(
                actor=owner,
                title=f"Show PG {unique_tag}",
                description="Integración",
                category="music",
                starts_at=starts,
                ends_at=starts + timedelta(hours=3),
                venue=VenueData(name="Estadio", address="Av 25", city=f"City-{unique_tag}"),
            )
            numbered = await inv_svc.add_section(
                actor=owner,
                event_id=event.id,
                name="Platea A",
                section_type=SectionType.NUMBERED,
                price_cents=15000,
                rows=[RowSpec(row_label="A", count=5), RowSpec(row_label="B", count=5)],
            )
            await inv_svc.add_section(
                actor=owner,
                event_id=event.id,
                name="Campo",
                section_type=SectionType.GENERAL,
                price_cents=8000,
                capacity=200,
            )
            await session.commit()

            # Nombre duplicado case/trim-insensitive
            with pytest.raises(SectionAlreadyExistsError):
                await inv_svc.add_section(
                    actor=owner,
                    event_id=event.id,
                    name="  platea a ",
                    section_type=SectionType.GENERAL,
                    price_cents=8000,
                    capacity=10,
                )

            seats = await inv_svc.list_seats(
                event_id=event.id,
                section_id=numbered.id,
                actor=owner,
            )
            assert len(seats) == 10

        # Carrera concurrente: publish vs add_section serializadas por SELECT ... FOR UPDATE
        async def _do_publish() -> str:
            async with session_factory() as s:
                svc = EventService(
                    event_repo=PostgresEventRepository(s),
                    section_repo=PostgresSectionRepository(s),
                    audit_log=PostgresAuditLogRepository(s),
                    outbox=PostgresOutboxRepository(s),
                )
                await svc.publish_event(actor=owner, event_id=event.id, trace_id="race-pub")
                await s.commit()
                return "published"

        async def _do_add_section() -> str:
            async with session_factory() as s:
                svc = InventoryService(
                    event_repo=PostgresEventRepository(s),
                    section_repo=PostgresSectionRepository(s),
                    audit_log=PostgresAuditLogRepository(s),
                    outbox=PostgresOutboxRepository(s),
                )
                try:
                    await svc.add_section(
                        actor=owner,
                        event_id=event.id,
                        name="VIP Tardío",
                        section_type=SectionType.GENERAL,
                        price_cents=30000,
                        capacity=50,
                    )
                    await s.commit()
                    return "added"
                except LayoutImmutableError:
                    await s.rollback()
                    return "rejected_immutable"

        pub_result, add_result = await asyncio.gather(_do_publish(), _do_add_section())
        assert pub_result == "published"
        assert add_result in ("added", "rejected_immutable")

        # Verificar que el evento quedó publicado y que outbox registró catalog.event.published.v1
        async with session_factory() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT event_type FROM catalog.outbox "
                        "WHERE aggregate_id = :eid"
                    ),
                    {"eid": event.id},
                )
            ).scalars().all()
            assert "catalog.event.published.v1" in rows
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_alembic_0002_outbox_relay_columns_marks_previous_rows_and_reverts():
    """D4: la migración 0002 agrega seq/trace_id/attempts/last_error, el índice parcial y marca las filas previas."""
    res = await asyncio.to_thread(_run_alembic, "downgrade", "base")
    assert res.returncode == 0, res.stderr
    res = await asyncio.to_thread(_run_alembic, "upgrade", "0001_initial_catalog")
    assert res.returncode == 0, res.stderr

    admin = create_async_engine(_migration_url())
    legacy_id = uuid4()
    try:
        async with admin.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO catalog.outbox (id, event_type, aggregate_id, payload) "
                    "VALUES (:id, 'catalog.event.published.v1', :agg, '{}'::jsonb)"
                ),
                {"id": legacy_id, "agg": uuid4()},
            )

        res = await asyncio.to_thread(_run_alembic, "upgrade", "head")
        assert res.returncode == 0, res.stderr

        async with admin.connect() as conn:
            columns = {
                r[0]
                for r in await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'catalog' AND table_name = 'outbox'"
                    )
                )
            }
            assert {"seq", "trace_id", "attempts", "last_error"} <= columns
            index_def = (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE schemaname = 'catalog' AND indexname = 'ix_catalog_outbox_unpublished'"
                    )
                )
            ).scalar_one()
            assert "(seq)" in index_def and "published_at IS NULL" in index_def
            legacy = (
                await conn.execute(
                    text("SELECT published_at, last_error, attempts FROM catalog.outbox WHERE id = :id"),
                    {"id": legacy_id},
                )
            ).one()
            assert legacy.published_at is not None
            assert legacy.last_error == "pre-relay"
            assert legacy.attempts == 0

        res = await asyncio.to_thread(_run_alembic, "downgrade", "0001_initial_catalog")
        assert res.returncode == 0, res.stderr
        async with admin.connect() as conn:
            columns = {
                r[0]
                for r in await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'catalog' AND table_name = 'outbox'"
                    )
                )
            }
            assert columns.isdisjoint({"seq", "trace_id", "attempts", "last_error"})

        res = await asyncio.to_thread(_run_alembic, "upgrade", "head")
        assert res.returncode == 0, res.stderr
    finally:
        await admin.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_outbox_enqueue_persists_trace_id_attempts_and_seq():
    res_up = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res_up.returncode == 0, res_up.stderr

    engine = create_async_engine(_catalog_svc_url())
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    aggregate_id = uuid4()
    try:
        async with session_factory() as session:
            outbox = PostgresOutboxRepository(session)
            await outbox.enqueue(
                event_type="catalog.event.updated.v1",
                aggregate_id=aggregate_id,
                payload={"k": 1},
                trace_id="trace-xyz",
            )
            await outbox.enqueue(
                event_type="catalog.event.updated.v1",
                aggregate_id=aggregate_id,
                payload={"k": 2},
            )
            await session.commit()

        async with session_factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT seq, trace_id, attempts, last_error, published_at "
                        "FROM catalog.outbox WHERE aggregate_id = :a ORDER BY seq"
                    ),
                    {"a": aggregate_id},
                )
            ).all()
        assert [r.trace_id for r in rows] == ["trace-xyz", None]
        assert all(r.attempts == 0 and r.last_error is None and r.published_at is None for r in rows)
        assert rows[0].seq < rows[1].seq
    finally:
        await engine.dispose()

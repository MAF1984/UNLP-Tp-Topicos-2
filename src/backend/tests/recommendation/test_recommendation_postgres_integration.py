"""Tests de integración real de Recommendation Service contra PostgreSQL (esquema reco)."""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from recommendation_app.domain.models import EventProjection, Participant, UserPreference, UserPurchase
from recommendation_app.infrastructure.db.tables import metadata
from recommendation_app.infrastructure.db.uow import make_uow_factory

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return (
        os.getenv("RECO_DATABASE_MIGRATION_URL")
        or os.getenv("DATABASE_MIGRATION_URL")
        or f"postgresql+asyncpg://{os.getenv('POSTGRES_USER', 'admin')}:{os.getenv('POSTGRES_PASSWORD', 'secret_password')}@{os.getenv('POSTGRES_HOST', 'localhost')}:{os.getenv('POSTGRES_PORT', '5432')}/{os.getenv('POSTGRES_DB', 'ticketera_db')}"
    )


@pytest.mark.asyncio
async def test_postgres_reco_uow_end_to_end() -> None:
    engine = create_async_engine(_db_url())
    try:
        async with engine.begin() as conn:
            await conn.execute(sa.text("CREATE SCHEMA IF NOT EXISTS reco"))
            await conn.run_sync(metadata.create_all)
    except Exception as exc:
        await engine.dispose()
        if os.getenv("REQUIRE_INTEGRATION") == "1":
            raise
        pytest.skip(f"PostgreSQL no disponible: {exc}")

    uow_factory = make_uow_factory(engine)
    suffix = uuid.uuid4().hex[:8]
    ev_id = f"ev-pg-{suffix}"
    user_id = f"u-pg-{suffix}"
    msg_id = f"msg-pg-{suffix}"
    now = datetime.now(UTC)

    try:
        async with uow_factory() as uow:
            assert await uow.record_inbox_if_new(msg_id, "recommendation-service") is True
            assert await uow.record_inbox_if_new(msg_id, "recommendation-service") is False

            await uow.upsert_event(
                EventProjection(
                    event_id=ev_id,
                    title="Jazz en Vivo",
                    description="Noche íntima",
                    category="Jazz",
                    owner_id="owner-pg",
                    venue_city="La Plata",
                    participants=(Participant(name="Cuarteto Sur", role="artista"),),
                    starts_at=now + timedelta(days=5),
                    status="PUBLISHED",
                    embedding=(0.6, 0.8),
                )
            )
            await uow.add_purchase(
                UserPurchase(
                    user_id=user_id,
                    event_id=ev_id,
                    order_id=f"ord-{suffix}",
                    purchased_at=now,
                    category="Jazz",
                    owner_id="owner-pg",
                )
            )
            await uow.upsert_user_preference(
                UserPreference(user_id=user_id, personalization_enabled=False, updated_at=now)
            )
            await uow.commit()

        async with uow_factory() as uow:
            ev = await uow.get_event(ev_id)
            assert ev is not None
            assert ev.purchase_count == 1
            assert ev.embedding == (0.6, 0.8)

            pref = await uow.get_user_preference(user_id)
            assert pref is not None
            assert pref.personalization_enabled is False

            deleted = await uow.delete_user_purchases(user_id)
            assert deleted == 1
            await uow.mark_event_cancelled(ev_id)
            await uow.commit()

        async with uow_factory() as uow:
            ev_after = await uow.get_event(ev_id)
            assert ev_after is not None
            assert ev_after.status == "CANCELLED"
    finally:
        await engine.dispose()

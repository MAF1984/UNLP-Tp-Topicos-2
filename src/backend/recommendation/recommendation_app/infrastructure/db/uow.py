"""Unit of Work PostgreSQL async para el esquema reco."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from recommendation_app.application.ports import RecoUnitOfWork
from recommendation_app.domain.models import EventProjection, Participant, UserPreference, UserPurchase
from recommendation_app.infrastructure.db.tables import (
    event_copurchases,
    event_projections,
    inbox_events,
    user_preferences,
    user_purchases,
)


def _participants_to_json(participants: Sequence[Participant]) -> list[dict[str, str]]:
    return [{"name": p.name, "role": p.role} for p in participants]


def _participants_from_json(raw: Any) -> tuple[Participant, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        Participant(name=str(item["name"]), role=str(item.get("role") or ""))
        for item in raw
        if isinstance(item, dict) and item.get("name")
    )


def _row_to_event(row: Any) -> EventProjection:
    emb_raw = row.embedding if isinstance(row.embedding, list) else []
    return EventProjection(
        event_id=row.event_id,
        title=row.title,
        description=row.description or "",
        category=row.category,
        owner_id=row.owner_id,
        venue_city=row.venue_city or "",
        participants=_participants_from_json(row.participants),
        starts_at=row.starts_at if row.starts_at.tzinfo else row.starts_at.replace(tzinfo=UTC),
        status=row.status,
        embedding=tuple(float(x) for x in emb_raw),
        purchase_count=int(row.purchase_count or 0),
    )


def _row_to_purchase(row: Any) -> UserPurchase:
    dt = row.purchased_at if row.purchased_at.tzinfo else row.purchased_at.replace(tzinfo=UTC)
    return UserPurchase(
        user_id=row.user_id,
        event_id=row.event_id,
        order_id=row.order_id,
        purchased_at=dt,
        category=row.category or "",
        owner_id=row.owner_id or "",
        participants=_participants_from_json(row.participants),
    )


class PostgresRecoUnitOfWork(RecoUnitOfWork):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> "PostgresRecoUnitOfWork":
        self._session = self._session_factory()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    def _require_session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UoW no inicializado: usar dentro de 'async with'")
        return self._session

    async def commit(self) -> None:
        await self._require_session().commit()

    async def record_inbox_if_new(self, message_id: str, consumer: str) -> bool:
        session = self._require_session()
        stmt = (
            pg_insert(inbox_events)
            .values(message_id=message_id, consumer=consumer)
            .on_conflict_do_nothing(index_elements=["message_id", "consumer"])
            .returning(inbox_events.c.message_id)
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none() is not None

    async def upsert_event(self, event: EventProjection) -> None:
        session = self._require_session()
        now = datetime.now(UTC)
        stmt = (
            pg_insert(event_projections)
            .values(
                event_id=event.event_id,
                title=event.title,
                description=event.description,
                category=event.category,
                owner_id=event.owner_id,
                venue_city=event.venue_city,
                participants=_participants_to_json(event.participants),
                starts_at=event.starts_at,
                status=event.status,
                embedding=list(event.embedding),
                purchase_count=event.purchase_count,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["event_id"],
                set_={
                    "title": event.title,
                    "description": event.description,
                    "category": event.category,
                    "owner_id": event.owner_id,
                    "venue_city": event.venue_city,
                    "participants": _participants_to_json(event.participants),
                    "starts_at": event.starts_at,
                    "status": event.status,
                    "embedding": list(event.embedding),
                    "updated_at": now,
                },
            )
        )
        await session.execute(stmt)

    async def mark_event_cancelled(self, event_id: str) -> None:
        session = self._require_session()
        stmt = (
            sa.update(event_projections)
            .where(event_projections.c.event_id == event_id)
            .values(status="CANCELLED", updated_at=datetime.now(UTC))
        )
        await session.execute(stmt)

    async def get_event(self, event_id: str) -> EventProjection | None:
        session = self._require_session()
        res = await session.execute(sa.select(event_projections).where(event_projections.c.event_id == event_id))
        row = res.first()
        return _row_to_event(row) if row is not None else None

    async def list_published_future_events(self, now: datetime) -> list[EventProjection]:
        session = self._require_session()
        stmt = sa.select(event_projections).where(
            event_projections.c.status == "PUBLISHED",
            event_projections.c.starts_at > now,
        )
        res = await session.execute(stmt)
        return [_row_to_event(row) for row in res.fetchall()]

    async def add_purchase(self, purchase: UserPurchase) -> None:
        session = self._require_session()
        stmt = (
            pg_insert(user_purchases)
            .values(
                user_id=purchase.user_id,
                event_id=purchase.event_id,
                order_id=purchase.order_id,
                purchased_at=purchase.purchased_at,
                category=purchase.category,
                owner_id=purchase.owner_id,
                participants=_participants_to_json(purchase.participants),
            )
            .on_conflict_do_nothing(index_elements=["user_id", "event_id", "order_id"])
            .returning(user_purchases.c.order_id)
        )
        res = await session.execute(stmt)
        if res.scalar_one_or_none() is not None:
            await session.execute(
                sa.update(event_projections)
                .where(event_projections.c.event_id == purchase.event_id)
                .values(purchase_count=event_projections.c.purchase_count + 1)
            )

    async def list_user_purchases(self, user_id: str) -> list[UserPurchase]:
        session = self._require_session()
        res = await session.execute(sa.select(user_purchases).where(user_purchases.c.user_id == user_id))
        return [_row_to_purchase(row) for row in res.fetchall()]

    async def list_all_purchases(self) -> list[UserPurchase]:
        session = self._require_session()
        res = await session.execute(sa.select(user_purchases))
        return [_row_to_purchase(row) for row in res.fetchall()]

    async def delete_user_purchases(self, user_id: str) -> int:
        session = self._require_session()
        res = await session.execute(sa.delete(user_purchases).where(user_purchases.c.user_id == user_id))
        return int(res.rowcount or 0)

    async def get_user_preference(self, user_id: str) -> UserPreference | None:
        session = self._require_session()
        res = await session.execute(sa.select(user_preferences).where(user_preferences.c.user_id == user_id))
        row = res.first()
        if row is None:
            return None
        dt = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=UTC)
        return UserPreference(
            user_id=row.user_id,
            personalization_enabled=bool(row.personalization_enabled),
            updated_at=dt,
        )

    async def upsert_user_preference(self, pref: UserPreference) -> UserPreference:
        session = self._require_session()
        stmt = (
            pg_insert(user_preferences)
            .values(
                user_id=pref.user_id,
                personalization_enabled=pref.personalization_enabled,
                updated_at=pref.updated_at,
            )
            .on_conflict_do_update(
                index_elements=["user_id"],
                set_={
                    "personalization_enabled": pref.personalization_enabled,
                    "updated_at": pref.updated_at,
                },
            )
        )
        await session.execute(stmt)
        return pref

    async def get_copurchase_scores(self, event_ids: Sequence[str]) -> dict[str, float]:
        if not event_ids:
            return {}
        session = self._require_session()
        stmt = sa.select(event_copurchases.c.related_event_id, event_copurchases.c.score).where(
            event_copurchases.c.event_id.in_(list(event_ids))
        )
        res = await session.execute(stmt)
        merged: dict[str, float] = {}
        for related_id, score in res.fetchall():
            merged[related_id] = max(merged.get(related_id, 0.0), float(score))
        return merged

    async def replace_copurchases(self, pairs: list[tuple[str, str, float]], computed_at: datetime) -> None:
        session = self._require_session()
        await session.execute(sa.delete(event_copurchases))
        if pairs:
            await session.execute(
                sa.insert(event_copurchases),
                [
                    {"event_id": ev_a, "related_event_id": ev_b, "score": score, "computed_at": computed_at}
                    for ev_a, ev_b, score in pairs
                ],
            )


def make_uow_factory(engine: AsyncEngine):
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return lambda: PostgresRecoUnitOfWork(session_factory)

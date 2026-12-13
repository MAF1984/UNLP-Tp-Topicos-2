import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from catalog_app.application.ports import (
    AuditLogPort,
    EventRepositoryPort,
    OutboxPort,
    OutboxRelayStorePort,
    PendingOutboxMessage,
    SectionRepositoryPort,
)
from catalog_app.domain.entities import (
    Event,
    EventStatus,
    InventorySection,
    ParticipantData,
    Seat,
    SectionType,
    VenueData,
)
from catalog_app.domain.exceptions import DuplicateSeatError, SectionAlreadyExistsError
from catalog_app.infrastructure.db.models import (
    AuditLogModel,
    EventModel,
    InventorySectionModel,
    OutboxModel,
    SeatModel,
)


def _to_event(m: EventModel) -> Event:
    participants = [
        ParticipantData(name=str(p["name"]), role=str(p["role"]))
        for p in (m.participants or [])
    ]
    return Event(
        id=m.id,
        owner_id=m.owner_id,
        title=m.title,
        description=m.description,
        category=m.category,
        status=EventStatus(m.status),
        starts_at=m.starts_at,
        ends_at=m.ends_at,
        venue=VenueData(name=m.venue_name, address=m.venue_address, city=m.venue_city),
        participants=participants,
        requires_queue=bool(m.requires_queue),
        published_at=m.published_at,
        cancelled_at=m.cancelled_at,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def _to_section(m: InventorySectionModel) -> InventorySection:
    return InventorySection(
        id=m.id,
        event_id=m.event_id,
        name=m.name,
        section_type=SectionType(m.section_type),
        price_cents=m.price_cents,
        currency=m.currency,
        capacity=m.capacity,
        max_per_order=m.max_per_order,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def _to_seat(m: SeatModel) -> Seat:
    return Seat(
        id=m.id,
        section_id=m.section_id,
        row_label=m.row_label,
        seat_number=m.seat_number,
        coord_x=m.coord_x,
        coord_y=m.coord_y,
    )


class PostgresEventRepository(EventRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, event: Event) -> Event:
        now = datetime.now(UTC)
        model = EventModel(
            id=event.id,
            owner_id=event.owner_id,
            title=event.title,
            description=event.description,
            category=event.category,
            status=event.status.value,
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            venue_name=event.venue.name,
            venue_address=event.venue.address,
            venue_city=event.venue.city,
            participants=[{"name": p.name, "role": p.role} for p in event.participants],
            requires_queue=event.requires_queue,
            published_at=event.published_at,
            cancelled_at=event.cancelled_at,
            created_at=event.created_at or now,
            updated_at=event.updated_at or now,
        )
        self._session.add(model)
        await self._session.flush()
        return _to_event(model)

    async def get_by_id(self, event_id: UUID, *, for_update: bool = False) -> Event | None:
        stmt = select(EventModel).where(EventModel.id == event_id)
        if for_update:
            stmt = stmt.with_for_update()
        res = await self._session.execute(stmt)
        model = res.scalar_one_or_none()
        return _to_event(model) if model is not None else None

    async def update(self, event: Event) -> Event:
        model = await self._session.get(EventModel, event.id)
        if model is None:
            return await self.create(event)
        model.title = event.title
        model.description = event.description
        model.category = event.category
        model.status = event.status.value
        model.starts_at = event.starts_at
        model.ends_at = event.ends_at
        model.venue_name = event.venue.name
        model.venue_address = event.venue.address
        model.venue_city = event.venue.city
        model.participants = [{"name": p.name, "role": p.role} for p in event.participants]
        model.requires_queue = event.requires_queue
        model.published_at = event.published_at
        model.cancelled_at = event.cancelled_at
        model.updated_at = event.updated_at or datetime.now(UTC)
        await self._session.flush()
        return _to_event(model)

    async def list_public(
        self,
        *,
        now: datetime,
        category: str | None = None,
        city: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        conditions = [
            EventModel.status == EventStatus.PUBLISHED.value,
            EventModel.ends_at >= now,
        ]
        if category:
            conditions.append(func.lower(func.btrim(EventModel.category)) == category.strip().lower())
        if city:
            conditions.append(func.lower(func.btrim(EventModel.venue_city)) == city.strip().lower())

        count_stmt = select(func.count()).select_from(EventModel).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(EventModel)
            .where(*conditions)
            .order_by(EventModel.starts_at.asc(), EventModel.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_event(r) for r in rows], total

    async def list_for_management(
        self,
        *,
        owner_id: UUID | None = None,
        status: EventStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        conditions = []
        if owner_id is not None:
            conditions.append(EventModel.owner_id == owner_id)
        if status is not None:
            conditions.append(EventModel.status == status.value)

        count_stmt = select(func.count()).select_from(EventModel).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(EventModel)
            .where(*conditions)
            .order_by(EventModel.created_at.desc(), EventModel.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_event(r) for r in rows], total


class PostgresSectionRepository(SectionRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_with_seats(
        self,
        section: InventorySection,
        seats: list[Seat],
    ) -> InventorySection:
        now = datetime.now(UTC)
        model = InventorySectionModel(
            id=section.id,
            event_id=section.event_id,
            name=section.name,
            section_type=section.section_type.value,
            price_cents=section.price_cents,
            currency=section.currency,
            capacity=section.capacity,
            max_per_order=section.max_per_order,
            created_at=section.created_at or now,
            updated_at=section.updated_at or now,
        )
        self._session.add(model)
        try:
            await self._session.flush()
            if seats:
                await self._session.execute(
                    sa.insert(SeatModel),
                    [
                        {
                            "id": s.id,
                            "section_id": s.section_id,
                            "row_label": s.row_label,
                            "seat_number": s.seat_number,
                            "coord_x": s.coord_x,
                            "coord_y": s.coord_y,
                        }
                        for s in seats
                    ],
                )
        except IntegrityError as exc:
            msg = str(exc.orig) if exc.orig else str(exc)
            if "uq_catalog_sections_event_name" in msg:
                raise SectionAlreadyExistsError(
                    "Ya existe una sección con ese nombre en el evento."
                ) from exc
            if "uq_catalog_seats_section_row_num" in msg:
                raise DuplicateSeatError("Asiento duplicado en la sección.") from exc
            raise
        return _to_section(model)

    async def get_by_id(self, event_id: UUID, section_id: UUID) -> InventorySection | None:
        stmt = select(InventorySectionModel).where(
            InventorySectionModel.id == section_id,
            InventorySectionModel.event_id == event_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_section(model) if model is not None else None

    async def exists_name(
        self,
        event_id: UUID,
        normalized_name: str,
        *,
        exclude_section_id: UUID | None = None,
    ) -> bool:
        conditions = [
            InventorySectionModel.event_id == event_id,
            func.lower(func.btrim(InventorySectionModel.name)) == normalized_name,
        ]
        if exclude_section_id is not None:
            conditions.append(InventorySectionModel.id != exclude_section_id)
        stmt = select(func.count()).select_from(InventorySectionModel).where(*conditions)
        return int((await self._session.execute(stmt)).scalar_one()) > 0

    async def list_by_event(self, event_id: UUID) -> list[InventorySection]:
        stmt = (
            select(InventorySectionModel)
            .where(InventorySectionModel.event_id == event_id)
            .order_by(InventorySectionModel.created_at.asc(), InventorySectionModel.id.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_section(r) for r in rows]

    async def count_by_event(self, event_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(InventorySectionModel)
            .where(InventorySectionModel.event_id == event_id)
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def update(self, section: InventorySection) -> InventorySection:
        model = await self._session.get(InventorySectionModel, section.id)
        if model is None:
            return await self.create_with_seats(section, [])
        model.name = section.name
        model.price_cents = section.price_cents
        model.currency = section.currency
        model.capacity = section.capacity
        model.max_per_order = section.max_per_order
        model.updated_at = section.updated_at or datetime.now(UTC)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise SectionAlreadyExistsError(
                "Ya existe una sección con ese nombre en el evento."
            ) from exc
        return _to_section(model)

    async def delete(self, section_id: UUID) -> None:
        model = await self._session.get(InventorySectionModel, section_id)
        if model is not None:
            await self._session.delete(model)
            await self._session.flush()

    async def list_seats(self, section_id: UUID) -> list[Seat]:
        stmt = (
            select(SeatModel)
            .where(SeatModel.section_id == section_id)
            .order_by(SeatModel.coord_y.asc(), SeatModel.row_label.asc(), SeatModel.seat_number.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_seat(r) for r in rows]


class PostgresAuditLogRepository(AuditLogPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        actor_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: str,
        previous_state: dict | None,
        new_state: dict | None,
        trace_id: str | None = None,
    ) -> None:
        entry = AuditLogModel(
            id=uuid4(),
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            previous_state=previous_state,
            new_state=new_state,
            trace_id=trace_id,
            created_at=datetime.now(UTC),
        )
        self._session.add(entry)
        await self._session.flush()


class PostgresOutboxRepository(OutboxPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        *,
        event_type: str,
        aggregate_id: UUID,
        payload: dict,
        trace_id: str | None = None,
    ) -> None:
        entry = OutboxModel(
            id=uuid4(),
            trace_id=trace_id,
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload=payload,
            published_at=None,
            created_at=datetime.now(UTC),
        )
        self._session.add(entry)
        await self._session.flush()


class PostgresOutboxRelayStore(OutboxRelayStorePort):
    """Lectura/marca de `catalog.outbox` para el relay, dentro de la transacción de la corrida."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claim_pending(self, limit: int) -> list[PendingOutboxMessage]:
        rows = await self._session.execute(
            sa.text(
                "SELECT id, aggregate_id, event_type, payload, trace_id, created_at, attempts "
                "FROM catalog.outbox WHERE published_at IS NULL ORDER BY seq LIMIT :n FOR UPDATE SKIP LOCKED"
            ),
            {"n": limit},
        )
        return [
            PendingOutboxMessage(
                message_id=str(r.id),
                event_type=r.event_type,
                aggregate_id=str(r.aggregate_id),
                payload=json.loads(r.payload) if isinstance(r.payload, str) else r.payload,
                trace_id=r.trace_id,
                created_at=r.created_at,
                attempts=r.attempts,
            )
            for r in rows.all()
        ]

    async def mark_published(self, message_id: str, now: datetime) -> None:
        await self._session.execute(
            sa.text("UPDATE catalog.outbox SET published_at = :now WHERE id = :id"),
            {"now": now, "id": UUID(message_id)},
        )

    async def record_failure(self, message_id: str, error: str) -> None:
        await self._session.execute(
            sa.text("UPDATE catalog.outbox SET attempts = attempts + 1, last_error = :e WHERE id = :id"),
            {"e": error[:1000], "id": UUID(message_id)},
        )

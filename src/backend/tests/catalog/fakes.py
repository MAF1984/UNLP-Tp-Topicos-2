"""Repositorios in-memory para tests unitarios, API y E2E de Catalog."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

from catalog_app.application.ports import (
    AuditLogPort,
    EventRepositoryPort,
    OutboxPort,
    SectionRepositoryPort,
)
from catalog_app.domain.entities import (
    Event,
    EventStatus,
    InventorySection,
    Seat,
)


class InMemoryEventRepository(EventRepositoryPort):
    def __init__(self) -> None:
        self.events: dict[UUID, Event] = {}

    async def create(self, event: Event) -> Event:
        self.events[event.id] = event
        return event

    async def get_by_id(self, event_id: UUID, *, for_update: bool = False) -> Event | None:
        return self.events.get(event_id)

    async def update(self, event: Event) -> Event:
        self.events[event.id] = event
        return event

    async def list_public(
        self,
        *,
        now: datetime,
        category: str | None = None,
        city: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        items = [
            e
            for e in self.events.values()
            if e.status == EventStatus.PUBLISHED and e.ends_at >= now
        ]
        if category:
            cat_low = category.strip().lower()
            items = [e for e in items if e.category.strip().lower() == cat_low]
        if city:
            city_low = city.strip().lower()
            items = [e for e in items if e.venue.city.strip().lower() == city_low]
        items.sort(key=lambda e: (e.starts_at, str(e.id)))
        total = len(items)
        offset = (page - 1) * page_size
        return items[offset : offset + page_size], total

    async def list_for_management(
        self,
        *,
        owner_id: UUID | None = None,
        status: EventStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        items = list(self.events.values())
        if owner_id is not None:
            items = [e for e in items if e.owner_id == owner_id]
        if status is not None:
            items = [e for e in items if e.status == status]
        items.sort(key=lambda e: (e.created_at, str(e.id)), reverse=True)
        total = len(items)
        offset = (page - 1) * page_size
        return items[offset : offset + page_size], total


class InMemorySectionRepository(SectionRepositoryPort):
    def __init__(self) -> None:
        self.sections: dict[UUID, InventorySection] = {}
        self.seats: dict[UUID, list[Seat]] = {}

    async def create_with_seats(
        self,
        section: InventorySection,
        seats: list[Seat],
    ) -> InventorySection:
        self.sections[section.id] = section
        self.seats[section.id] = list(seats)
        return section

    async def get_by_id(self, event_id: UUID, section_id: UUID) -> InventorySection | None:
        sec = self.sections.get(section_id)
        if sec is None or sec.event_id != event_id:
            return None
        return sec

    async def exists_name(
        self,
        event_id: UUID,
        normalized_name: str,
        *,
        exclude_section_id: UUID | None = None,
    ) -> bool:
        for sec in self.sections.values():
            if sec.event_id != event_id:
                continue
            if exclude_section_id is not None and sec.id == exclude_section_id:
                continue
            if sec.name.strip().lower() == normalized_name:
                return True
        return False

    async def list_by_event(self, event_id: UUID) -> list[InventorySection]:
        items = [s for s in self.sections.values() if s.event_id == event_id]
        items.sort(key=lambda s: (s.created_at, str(s.id)))
        return items

    async def count_by_event(self, event_id: UUID) -> int:
        return sum(1 for s in self.sections.values() if s.event_id == event_id)

    async def update(self, section: InventorySection) -> InventorySection:
        self.sections[section.id] = section
        return section

    async def delete(self, section_id: UUID) -> None:
        self.sections.pop(section_id, None)
        self.seats.pop(section_id, None)

    async def list_seats(self, section_id: UUID) -> list[Seat]:
        items = list(self.seats.get(section_id, []))
        items.sort(key=lambda s: (s.coord_y, s.row_label, s.seat_number))
        return items


class InMemoryAuditLog(AuditLogPort):
    def __init__(self) -> None:
        self.records: list[dict] = []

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
        self.records.append(
            {
                "id": uuid4(),
                "actor_id": actor_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "previous_state": previous_state,
                "new_state": new_state,
                "trace_id": trace_id,
                "created_at": datetime.now(UTC),
            }
        )


class InMemoryOutbox(OutboxPort):
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def enqueue(
        self,
        *,
        event_type: str,
        aggregate_id: UUID,
        payload: dict,
        trace_id: str | None = None,
    ) -> None:
        self.events.append(
            {
                "id": uuid4(),
                "trace_id": trace_id,
                "event_type": event_type,
                "aggregate_id": aggregate_id,
                "payload": payload,
                "published_at": None,
                "created_at": datetime.now(UTC),
            }
        )


# --- relay del outbox -------------------------------------------------------------------------------------------


class FakeRelayStore:
    """Outbox en memoria con la semántica del relay: orden por seq, published_at, attempts y last_error."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self._seq = 0

    def add(self, event_type: str, payload: dict | None = None, *, trace_id: str | None = None, aggregate_id=None):
        self._seq += 1
        row = {
            "id": uuid4(),
            "seq": self._seq,
            "event_type": event_type,
            "aggregate_id": aggregate_id or uuid4(),
            "payload": payload if payload is not None else {"n": self._seq},
            "trace_id": trace_id,
            "created_at": datetime.now(UTC),
            "published_at": None,
            "attempts": 0,
            "last_error": None,
        }
        self.rows.append(row)
        return row

    def row(self, seq: int) -> dict:
        return next(r for r in self.rows if r["seq"] == seq)

    async def claim_pending(self, limit: int):
        from catalog_app.application.ports import PendingOutboxMessage

        pending = sorted((r for r in self.rows if r["published_at"] is None), key=lambda r: r["seq"])[:limit]
        return [
            PendingOutboxMessage(
                message_id=str(r["id"]),
                event_type=r["event_type"],
                aggregate_id=str(r["aggregate_id"]),
                payload=r["payload"],
                trace_id=r["trace_id"],
                created_at=r["created_at"],
                attempts=r["attempts"],
            )
            for r in pending
        ]

    def _by_message_id(self, message_id: str) -> dict:
        return next(r for r in self.rows if str(r["id"]) == message_id)

    async def mark_published(self, message_id: str, now: datetime) -> None:
        self._by_message_id(message_id)["published_at"] = now

    async def record_failure(self, message_id: str, error: str) -> None:
        row = self._by_message_id(message_id)
        row["attempts"] += 1
        row["last_error"] = error


class FakeRelayUnitOfWork:
    def __init__(self, store: FakeRelayStore) -> None:
        self.outbox = store

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        return None


class FakePublisher:
    """Publicador de prueba: guarda lo publicado y puede fallar o devolver no ruteable ciertos tipos."""

    def __init__(self, *, fail_times: int = 0, unroutable_types: set[str] | None = None) -> None:
        self.published: list = []
        self._fail_times = fail_times
        self.unroutable_types = unroutable_types or set()

    async def publish(self, message) -> None:
        from catalog_app.application.ports import EventPublishError, UnroutableEventError

        if message.type in self.unroutable_types:
            raise UnroutableEventError(f"UNROUTABLE: {message.type}")
        if self._fail_times > 0:
            self._fail_times -= 1
            raise EventPublishError("broker caído")
        self.published.append(message)


class InMemoryReadServices:
    """Las cargas de la caché usan los mismos servicios en memoria que el resto de la app de pruebas."""

    def __init__(self, event_svc, inv_svc, search_service=None) -> None:
        self._services = (event_svc, inv_svc)
        self._search_service = search_service

    @asynccontextmanager
    async def open(self):
        yield self._services

    @asynccontextmanager
    async def open_search(self):
        yield self._search_service

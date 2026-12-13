from datetime import UTC, datetime
from uuid import UUID, uuid4

from catalog_app.application.ports import (
    AuditLogPort,
    EventRepositoryPort,
    OutboxPort,
    SectionRepositoryPort,
)
from catalog_app.domain.entities import (
    MAX_PARTICIPANTS_PER_EVENT,
    Actor,
    Event,
    EventStatus,
    InventorySection,
    ParticipantData,
    Role,
    SectionType,
    VenueData,
)
from catalog_app.domain.exceptions import (
    EventCancelledError,
    EventNotFoundError,
    EventNotPublishableError,
    EventPublishedImmutableFieldsError,
    ForbiddenOwnershipError,
    ForbiddenRoleError,
    InvalidStateTransitionError,
    ValidationError,
)


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValidationError(f"{field_name} debe incluir zona horaria (UTC).")
    return dt.astimezone(UTC)


def _validate_venue(venue: VenueData) -> VenueData:
    name = venue.name.strip()
    address = venue.address.strip()
    city = venue.city.strip()
    if not name or len(name) > 200:
        raise ValidationError("venue.name es obligatorio (máx. 200 caracteres).")
    if not address or len(address) > 300:
        raise ValidationError("venue.address es obligatorio (máx. 300 caracteres).")
    if not city or len(city) > 120:
        raise ValidationError("venue.city es obligatorio (máx. 120 caracteres).")
    return VenueData(name=name, address=address, city=city)


def _validate_participants(participants: list[ParticipantData]) -> list[ParticipantData]:
    if len(participants) > MAX_PARTICIPANTS_PER_EVENT:
        raise ValidationError(f"Máximo {MAX_PARTICIPANTS_PER_EVENT} participantes por evento.")
    cleaned: list[ParticipantData] = []
    for p in participants:
        name = p.name.strip()
        role = p.role.strip()
        if not name or len(name) > 120 or not role or len(role) > 64:
            raise ValidationError("Cada participante debe tener name y role válidos.")
        cleaned.append(ParticipantData(name=name, role=role))
    return cleaned


def _require_manager_role(actor: Actor) -> None:
    if actor.role not in (Role.ADMIN, Role.EVENT_OWNER):
        raise ForbiddenRoleError("Solo event_owner o admin pueden gestionar eventos.")


def _require_ownership(actor: Actor, event: Event) -> None:
    if actor.role != Role.ADMIN and event.owner_id != actor.user_id:
        raise ForbiddenOwnershipError("No posee permisos sobre un evento de otro propietario.")


def _event_snapshot(event: Event) -> dict:
    """Campos del evento comunes a `published`, `cancelled` y `updated` (spec catalog-event-relay)."""
    return {
        "event_id": str(event.id),
        "title": event.title,
        "category": event.category,
        "owner_id": str(event.owner_id),
        "participants": [{"name": p.name, "role": p.role} for p in event.participants],
        "starts_at": event.starts_at.isoformat(),
        "status": event.status.value,
    }


def _event_detail(event: Event) -> dict:
    """Campos de detalle de `published` y `updated` (aditivos en v1): descripción, sede y `requires_queue`."""
    return {"description": event.description, "venue_city": event.venue.city, "requires_queue": event.requires_queue}


_UPDATABLE_FIELDS = ("title", "description", "category", "participants", "requires_queue")


def _editable_values(event: Event) -> dict:
    return {
        "title": event.title,
        "description": event.description,
        "category": event.category,
        "participants": [(p.name, p.role) for p in event.participants],
        "requires_queue": event.requires_queue,
    }


class EventService:
    def __init__(
        self,
        *,
        event_repo: EventRepositoryPort,
        section_repo: SectionRepositoryPort,
        audit_log: AuditLogPort,
        outbox: OutboxPort,
    ) -> None:
        self._event_repo = event_repo
        self._section_repo = section_repo
        self._audit_log = audit_log
        self._outbox = outbox

    async def create_event(
        self,
        *,
        actor: Actor,
        title: str,
        description: str,
        category: str,
        starts_at: datetime,
        ends_at: datetime,
        venue: VenueData,
        participants: list[ParticipantData] | None = None,
        requires_queue: bool = False,
    ) -> Event:
        _require_manager_role(actor)
        clean_title = title.strip()
        clean_category = category.strip()
        if not clean_title or len(clean_title) > 200:
            raise ValidationError("title es obligatorio (máx. 200 caracteres).")
        if len(description) > 5000:
            raise ValidationError("description excede 5000 caracteres.")
        if not clean_category or len(clean_category) > 64:
            raise ValidationError("category es obligatorio (máx. 64 caracteres).")

        now = datetime.now(UTC)
        starts_utc = _ensure_utc(starts_at, "starts_at")
        ends_utc = _ensure_utc(ends_at, "ends_at")
        if starts_utc <= now:
            raise ValidationError("starts_at debe ser una fecha futura.")
        if ends_utc <= starts_utc:
            raise ValidationError("ends_at debe ser posterior a starts_at.")

        clean_venue = _validate_venue(venue)
        clean_participants = _validate_participants(participants or [])

        event = Event(
            id=uuid4(),
            owner_id=actor.user_id,
            title=clean_title,
            description=description,
            category=clean_category,
            status=EventStatus.DRAFT,
            starts_at=starts_utc,
            ends_at=ends_utc,
            venue=clean_venue,
            participants=clean_participants,
            requires_queue=requires_queue,
            created_at=now,
            updated_at=now,
        )
        return await self._event_repo.create(event)

    async def update_event(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        title: str | None = None,
        description: str | None = None,
        category: str | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        venue: VenueData | None = None,
        participants: list[ParticipantData] | None = None,
        requires_queue: bool | None = None,
        trace_id: str | None = None,
    ) -> Event:
        _require_manager_role(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        if event.status == EventStatus.CANCELLED:
            raise EventCancelledError("No se puede modificar un evento cancelado.")

        if event.status == EventStatus.PUBLISHED and (
            starts_at is not None or ends_at is not None or venue is not None
        ):
            raise EventPublishedImmutableFieldsError(
                "No se pueden modificar fechas ni venue de un evento publicado."
            )

        previous_values = _editable_values(event)
        previous_snapshot = {
            "title": event.title,
            "description": event.description,
            "category": event.category,
            "status": event.status.value,
        }

        now = datetime.now(UTC)
        if title is not None:
            clean_title = title.strip()
            if not clean_title or len(clean_title) > 200:
                raise ValidationError("title inválido.")
            event.title = clean_title
        if description is not None:
            if len(description) > 5000:
                raise ValidationError("description excede 5000 caracteres.")
            event.description = description
        if category is not None:
            clean_cat = category.strip()
            if not clean_cat or len(clean_cat) > 64:
                raise ValidationError("category inválido.")
            event.category = clean_cat
        if starts_at is not None or ends_at is not None:
            new_starts = _ensure_utc(starts_at, "starts_at") if starts_at else event.starts_at
            new_ends = _ensure_utc(ends_at, "ends_at") if ends_at else event.ends_at
            if new_starts <= now:
                raise ValidationError("starts_at debe ser una fecha futura.")
            if new_ends <= new_starts:
                raise ValidationError("ends_at debe ser posterior a starts_at.")
            event.starts_at = new_starts
            event.ends_at = new_ends
        if venue is not None:
            event.venue = _validate_venue(venue)
        if participants is not None:
            event.participants = _validate_participants(participants)
        if requires_queue is not None:
            event.requires_queue = requires_queue

        event.updated_at = now
        updated = await self._event_repo.update(event)

        if updated.status == EventStatus.PUBLISHED:
            new_values = _editable_values(updated)
            changed_fields = [f for f in _UPDATABLE_FIELDS if new_values[f] != previous_values[f]]
            if changed_fields:
                await self._outbox.enqueue(
                    event_type="catalog.event.updated.v1",
                    aggregate_id=event.id,
                    payload={**_event_snapshot(updated), **_event_detail(updated), "changed_fields": changed_fields},
                    trace_id=trace_id,
                )

        if actor.role == Role.ADMIN and actor.user_id != event.owner_id:
            await self._audit_log.record(
                actor_id=actor.user_id,
                action="ADMIN_OVERRIDE_EDIT",
                resource_type="event",
                resource_id=str(event.id),
                previous_state=previous_snapshot,
                new_state={
                    "title": updated.title,
                    "description": updated.description,
                    "category": updated.category,
                    "status": updated.status.value,
                },
                trace_id=trace_id,
            )
        return updated

    async def publish_event(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        trace_id: str | None = None,
    ) -> Event:
        _require_manager_role(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        if not event.can_transition_to(EventStatus.PUBLISHED):
            raise InvalidStateTransitionError(
                f"No es posible publicar un evento en estado {event.status.value}."
            )

        now = datetime.now(UTC)
        if event.starts_at <= now:
            raise EventNotPublishableError("No se puede publicar un evento con fecha pasada.")

        sections = await self._section_repo.list_by_event(event.id)
        if not sections:
            raise EventNotPublishableError(
                "El evento debe tener al menos una sección de inventario para publicarse."
            )

        prev_status = event.status.value
        event.status = EventStatus.PUBLISHED
        event.published_at = now
        event.updated_at = now
        updated = await self._event_repo.update(event)

        await self._audit_log.record(
            actor_id=actor.user_id,
            action="EVENT_PUBLISHED",
            resource_type="event",
            resource_id=str(event.id),
            previous_state={"status": prev_status},
            new_state={"status": updated.status.value, "published_at": now.isoformat()},
            trace_id=trace_id,
        )
        sections_payload = [await self._section_payload(s) for s in sections]
        await self._outbox.enqueue(
            event_type="catalog.event.published.v1",
            aggregate_id=event.id,
            payload={
                **_event_snapshot(updated),
                **_event_detail(updated),
                "published_at": now.isoformat(),
                "sections": sections_payload,
            },
            trace_id=trace_id,
        )
        return updated

    async def _section_payload(self, section: InventorySection) -> dict:
        payload = {
            "section_id": str(section.id),
            "name": section.name,
            "section_type": section.section_type.value,
            "price_cents": section.price_cents,
            "currency": section.currency,
            "capacity": section.capacity,
            "max_per_order": section.max_per_order,
        }
        if section.section_type == SectionType.NUMBERED:
            seats = await self._section_repo.list_seats(section.id)
            payload["seats"] = [
                {"seat_id": str(seat.id), "row": seat.row_label, "number": seat.seat_number}
                for seat in seats
            ]
        return payload

    async def cancel_event(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        trace_id: str | None = None,
    ) -> Event:
        _require_manager_role(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        if not event.can_transition_to(EventStatus.CANCELLED):
            raise InvalidStateTransitionError(
                f"No es posible cancelar un evento en estado {event.status.value}."
            )

        now = datetime.now(UTC)
        prev_status = event.status.value
        event.status = EventStatus.CANCELLED
        event.cancelled_at = now
        event.updated_at = now
        updated = await self._event_repo.update(event)

        await self._audit_log.record(
            actor_id=actor.user_id,
            action="EVENT_CANCELLED",
            resource_type="event",
            resource_id=str(event.id),
            previous_state={"status": prev_status},
            new_state={"status": updated.status.value, "cancelled_at": now.isoformat()},
            trace_id=trace_id,
        )
        await self._outbox.enqueue(
            event_type="catalog.event.cancelled.v1",
            aggregate_id=event.id,
            payload={
                **_event_snapshot(updated),
                "previous_status": prev_status,
                "cancelled_at": now.isoformat(),
            },
            trace_id=trace_id,
        )
        return updated

    async def get_event(self, *, event_id: UUID, actor: Actor | None) -> Event:
        event = await self._event_repo.get_by_id(event_id, for_update=False)
        if event is None or not event.is_visible_to(actor):
            raise EventNotFoundError("Evento no encontrado.")
        return event

    async def list_public_events(
        self,
        *,
        category: str | None = None,
        city: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        if page < 1 or page_size < 1 or page_size > 100:
            raise ValidationError("Parámetros de paginación inválidos (page >= 1, 1..100).")
        return await self._event_repo.list_public(
            now=datetime.now(UTC),
            category=category,
            city=city,
            page=page,
            page_size=page_size,
        )

    async def list_management_events(
        self,
        *,
        actor: Actor,
        status: EventStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]:
        _require_manager_role(actor)
        if page < 1 or page_size < 1 or page_size > 100:
            raise ValidationError("Parámetros de paginación inválidos (page >= 1, 1..100).")
        owner_filter = None if actor.role == Role.ADMIN else actor.user_id
        return await self._event_repo.list_for_management(
            owner_id=owner_filter,
            status=status,
            page=page,
            page_size=page_size,
        )

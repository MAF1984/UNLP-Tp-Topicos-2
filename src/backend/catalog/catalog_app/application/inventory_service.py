from datetime import UTC, datetime
from uuid import UUID, uuid4

from catalog_app.application.ports import (
    AuditLogPort,
    EventRepositoryPort,
    OutboxPort,
    SectionRepositoryPort,
)
from catalog_app.domain.entities import (
    DEFAULT_MAX_PER_ORDER,
    MAX_PER_ORDER_CAP,
    MAX_SEATS_PER_SECTION,
    Actor,
    Event,
    EventStatus,
    InventorySection,
    Role,
    RowSpec,
    Seat,
    SectionType,
)
from catalog_app.domain.exceptions import (
    DuplicateSeatError,
    EventCancelledError,
    EventNotFoundError,
    ForbiddenOwnershipError,
    ForbiddenRoleError,
    LayoutImmutableError,
    SeatLimitExceededError,
    SectionAlreadyExistsError,
    SectionNotFoundError,
    SectionNotNumberedError,
    ValidationError,
)


def _require_manager(actor: Actor) -> None:
    if actor.role not in (Role.ADMIN, Role.EVENT_OWNER):
        raise ForbiddenRoleError("Solo event_owner o admin pueden gestionar secciones.")


def _require_ownership(actor: Actor, event: Event) -> None:
    if actor.role != Role.ADMIN and event.owner_id != actor.user_id:
        raise ForbiddenOwnershipError("No posee permisos sobre un evento de otro propietario.")


def _normalize_currency(currency: str) -> str:
    clean = currency.strip().upper()
    if len(clean) != 3 or not clean.isalpha():
        raise ValidationError("currency debe ser un código ISO-4217 de 3 letras.")
    return clean


def _generate_seats(section_id: UUID, rows: list[RowSpec]) -> list[Seat]:
    if not rows:
        raise ValidationError("Una sección NUMBERED requiere al menos una fila en rows.")
    total_seats = sum(r.count for r in rows)
    if total_seats <= 0:
        raise ValidationError("La cantidad total de asientos debe ser mayor a 0.")
    if total_seats > MAX_SEATS_PER_SECTION:
        raise SeatLimitExceededError(
            f"Una sección numerada no puede superar {MAX_SEATS_PER_SECTION} asientos."
        )

    seats: list[Seat] = []
    seen: set[tuple[str, int]] = set()
    for row_idx, spec in enumerate(rows):
        label = spec.row_label.strip()
        if not label or len(label) > 16:
            raise ValidationError("row_label es obligatorio (máx. 16 caracteres).")
        if spec.count < 1 or spec.start_number < 1:
            raise ValidationError("count y start_number deben ser >= 1.")
        y = spec.coord_y if spec.coord_y is not None else row_idx
        for offset in range(spec.count):
            num = spec.start_number + offset
            key = (label, num)
            if key in seen:
                raise DuplicateSeatError(f"Asiento duplicado en fila {label}, número {num}.")
            seen.add(key)
            seats.append(
                Seat(
                    id=uuid4(),
                    section_id=section_id,
                    row_label=label,
                    seat_number=num,
                    coord_x=offset,
                    coord_y=y,
                )
            )
    return seats


class InventoryService:
    def __init__(
        self,
        *,
        event_repo: EventRepositoryPort,
        section_repo: SectionRepositoryPort,
        audit_log: AuditLogPort,
        outbox: OutboxPort,
        min_required_capacity: int = 0,
    ) -> None:
        self._event_repo = event_repo
        self._section_repo = section_repo
        self._audit_log = audit_log
        self._outbox = outbox
        self._min_required_capacity = min_required_capacity

    async def add_section(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        name: str,
        section_type: SectionType,
        price_cents: int,
        currency: str = "ARS",
        capacity: int | None = None,
        max_per_order: int | None = None,
        rows: list[RowSpec] | None = None,
    ) -> InventorySection:
        _require_manager(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        if event.status == EventStatus.CANCELLED:
            raise EventCancelledError("No se pueden agregar secciones a un evento cancelado.")
        if event.status == EventStatus.PUBLISHED:
            raise LayoutImmutableError("No se pueden agregar secciones a un evento publicado.")

        clean_name = name.strip()
        if not clean_name or len(clean_name) > 120:
            raise ValidationError("name es obligatorio (máx. 120 caracteres).")
        if price_cents < 0:
            raise ValidationError("price_cents debe ser >= 0.")
        clean_currency = _normalize_currency(currency)

        if await self._section_repo.exists_name(event.id, clean_name.lower()):
            raise SectionAlreadyExistsError("Ya existe una sección con ese nombre en el evento.")

        section_id = uuid4()
        seats: list[Seat] = []
        if section_type == SectionType.NUMBERED:
            if rows is None:
                raise ValidationError("Una sección NUMBERED requiere definir rows.")
            seats = _generate_seats(section_id, rows)
            resolved_capacity = len(seats)
        else:
            if rows is not None:
                raise ValidationError("Una sección GENERAL no acepta definición de rows.")
            if capacity is None or capacity < 1:
                raise ValidationError("Una sección GENERAL requiere capacity >= 1.")
            resolved_capacity = capacity

        default_limit = min(DEFAULT_MAX_PER_ORDER[section_type], resolved_capacity)
        resolved_max = default_limit if max_per_order is None else max_per_order
        if resolved_max < 1 or resolved_max > MAX_PER_ORDER_CAP or resolved_max > resolved_capacity:
            raise ValidationError(
                f"max_per_order debe estar entre 1 y min(capacity, {MAX_PER_ORDER_CAP})."
            )

        now = datetime.now(UTC)
        section = InventorySection(
            id=section_id,
            event_id=event.id,
            name=clean_name,
            section_type=section_type,
            price_cents=price_cents,
            currency=clean_currency,
            capacity=resolved_capacity,
            max_per_order=resolved_max,
            created_at=now,
            updated_at=now,
        )
        return await self._section_repo.create_with_seats(section, seats)

    async def update_section(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        section_id: UUID,
        name: str | None = None,
        price_cents: int | None = None,
        currency: str | None = None,
        capacity: int | None = None,
        max_per_order: int | None = None,
        trace_id: str | None = None,
    ) -> InventorySection:
        _require_manager(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        section = await self._section_repo.get_by_id(event.id, section_id)
        if section is None:
            raise SectionNotFoundError("Sección no encontrada.")

        if event.status == EventStatus.CANCELLED:
            raise EventCancelledError("No se pueden modificar secciones de un evento cancelado.")

        prev_capacity = section.capacity
        now = datetime.now(UTC)

        if event.status == EventStatus.PUBLISHED:
            if section.section_type == SectionType.NUMBERED:
                raise LayoutImmutableError(
                    "El layout de una sección numerada publicada es inmutable."
                )
            if name is not None or price_cents is not None or currency is not None or max_per_order is not None:
                raise LayoutImmutableError(
                    "En un evento publicado solo se permite ajustar capacity de secciones GENERAL."
                )
            if capacity is None:
                raise ValidationError("Debe informar la nueva capacity.")
            min_cap = max(1, self._min_required_capacity, section.max_per_order)
            if capacity < min_cap:
                raise ValidationError(f"capacity debe ser >= {min_cap}.")
            section.capacity = capacity
            section.updated_at = now
            updated = await self._section_repo.update(section)
            await self._audit_log.record(
                actor_id=actor.user_id,
                action="SECTION_CAPACITY_CHANGED",
                resource_type="section",
                resource_id=str(section.id),
                previous_state={"capacity": prev_capacity},
                new_state={"capacity": updated.capacity},
                trace_id=trace_id,
            )
            await self._outbox.enqueue(
                event_type="catalog.section.capacity_changed.v1",
                aggregate_id=event.id,
                payload={
                    "event_id": str(event.id),
                    "section_id": str(section.id),
                    "previous_capacity": prev_capacity,
                    "new_capacity": updated.capacity,
                },
                trace_id=trace_id,
            )
            return updated

        # Estado DRAFT
        if name is not None:
            clean_name = name.strip()
            if not clean_name or len(clean_name) > 120:
                raise ValidationError("name inválido.")
            if await self._section_repo.exists_name(
                event.id, clean_name.lower(), exclude_section_id=section.id
            ):
                raise SectionAlreadyExistsError("Ya existe una sección con ese nombre en el evento.")
            section.name = clean_name
        if price_cents is not None:
            if price_cents < 0:
                raise ValidationError("price_cents debe ser >= 0.")
            section.price_cents = price_cents
        if currency is not None:
            section.currency = _normalize_currency(currency)
        if capacity is not None:
            if section.section_type == SectionType.NUMBERED:
                raise ValidationError("En secciones NUMBERED la capacidad deriva de los asientos.")
            if capacity < 1:
                raise ValidationError("capacity debe ser >= 1.")
            section.capacity = capacity
        if max_per_order is not None:
            if max_per_order < 1 or max_per_order > MAX_PER_ORDER_CAP or max_per_order > section.capacity:
                raise ValidationError(
                    f"max_per_order debe estar entre 1 y min(capacity, {MAX_PER_ORDER_CAP})."
                )
            section.max_per_order = max_per_order
        elif section.max_per_order > section.capacity:
            section.max_per_order = section.capacity

        section.updated_at = now
        return await self._section_repo.update(section)

    async def delete_section(
        self,
        *,
        actor: Actor,
        event_id: UUID,
        section_id: UUID,
    ) -> None:
        _require_manager(actor)
        event = await self._event_repo.get_by_id(event_id, for_update=True)
        if event is None:
            raise EventNotFoundError("Evento no encontrado.")
        _require_ownership(actor, event)

        section = await self._section_repo.get_by_id(event.id, section_id)
        if section is None:
            raise SectionNotFoundError("Sección no encontrada.")

        if event.status == EventStatus.CANCELLED:
            raise EventCancelledError("No se pueden eliminar secciones de un evento cancelado.")
        if event.status == EventStatus.PUBLISHED:
            raise LayoutImmutableError("No se pueden eliminar secciones de un evento publicado.")

        await self._section_repo.delete(section.id)

    async def list_sections(
        self,
        *,
        event_id: UUID,
        actor: Actor | None,
    ) -> list[InventorySection]:
        event = await self._event_repo.get_by_id(event_id, for_update=False)
        if event is None or not event.is_visible_to(actor):
            raise EventNotFoundError("Evento no encontrado.")
        return await self._section_repo.list_by_event(event.id)

    async def list_seats(
        self,
        *,
        event_id: UUID,
        section_id: UUID,
        actor: Actor | None,
    ) -> list[Seat]:
        event = await self._event_repo.get_by_id(event_id, for_update=False)
        if event is None or not event.is_visible_to(actor):
            raise EventNotFoundError("Evento no encontrado.")
        section = await self._section_repo.get_by_id(event.id, section_id)
        if section is None:
            raise SectionNotFoundError("Sección no encontrada.")
        if section.section_type != SectionType.NUMBERED:
            raise SectionNotNumberedError("La sección solicitada no es de modalidad NUMBERED.")
        return await self._section_repo.list_seats(section.id)

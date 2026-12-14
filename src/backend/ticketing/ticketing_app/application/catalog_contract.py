"""Capa anticorrupción de los eventos de Catalog (design D2, D6): traduce el envelope al vocabulario de Ticketing.

Valida solo lo que Ticketing usa e ignora los campos que no conoce (v1 evoluciona de forma aditiva). Todo payload que
no cumple el contrato lanza `InvalidCatalogEvent`: sigue el camino normal de reintento y DLQ, no se descarta."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from ticketing_app.application.ports import ProjectedSeat, ProjectedSection

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY_CHANGED = "catalog.section.capacity_changed.v1"

_SECTION_TYPES = {"NUMBERED", "GENERAL"}


class InvalidCatalogEvent(Exception):
    """El mensaje no cumple el contrato de eventos de Catalog."""


@dataclass(frozen=True)
class PublishedEvent:
    event_id: uuid.UUID
    occurred_at: datetime
    sections: tuple[ProjectedSection, ...]
    requires_queue: bool = False
    starts_at: datetime | None = None


@dataclass(frozen=True)
class CancelledEvent:
    event_id: uuid.UUID
    occurred_at: datetime


@dataclass(frozen=True)
class UpdatedEvent:
    event_id: uuid.UUID
    occurred_at: datetime
    requires_queue: bool = False
    starts_at: datetime | None = None


@dataclass(frozen=True)
class CapacityChangedEvent:
    event_id: uuid.UUID
    section_id: uuid.UUID
    new_capacity: int
    occurred_at: datetime


CatalogEvent = PublishedEvent | CancelledEvent | UpdatedEvent | CapacityChangedEvent


def _field(data, name: str, context: str):
    if not isinstance(data, dict) or name not in data:
        raise InvalidCatalogEvent(f"{context}: falta el campo requerido {name!r}")
    return data[name]


def _uuid(data, name: str, context: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(_field(data, name, context)))
    except ValueError as error:
        raise InvalidCatalogEvent(f"{context}: {name} no es un UUID") from error


def _int(data, name: str, context: str, minimum: int) -> int:
    value = _field(data, name, context)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise InvalidCatalogEvent(f"{context}: {name} debe ser un entero >= {minimum}")
    return value


def _optional_bool(data, name: str, context: str, default: bool = False) -> bool:
    """Campo aditivo de v1: si falta, el productor es anterior al campo y vale `default`."""
    value = data.get(name, default)
    if not isinstance(value, bool):
        raise InvalidCatalogEvent(f"{context}: {name} debe ser booleano")
    return value


def _optional_datetime(data, name: str, context: str) -> datetime | None:
    raw = data.get(name)
    if raw is None or raw == "":
        return None
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise InvalidCatalogEvent(f"{context}: {name} no es una fecha ISO 8601") from error
    if value.tzinfo is None:
        raise InvalidCatalogEvent(f"{context}: {name} debe incluir zona horaria")
    return value


def _text(data, name: str, context: str) -> str:
    value = _field(data, name, context)
    if not isinstance(value, str) or not value:
        raise InvalidCatalogEvent(f"{context}: {name} debe ser un texto no vacío")
    return value


def _occurred_at(envelope: dict) -> datetime:
    raw = _field(envelope, "occurred_at", "envelope")
    try:
        value = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as error:
        raise InvalidCatalogEvent("envelope: occurred_at no es una fecha ISO 8601") from error
    if value.tzinfo is None:
        raise InvalidCatalogEvent("envelope: occurred_at debe incluir zona horaria")
    return value


def _section(raw, index: int) -> ProjectedSection:
    context = f"sections[{index}]"
    section_type = _field(raw, "section_type", context)
    if section_type not in _SECTION_TYPES:
        raise InvalidCatalogEvent(f"{context}: section_type inválido {section_type!r}")
    section_id = _uuid(raw, "section_id", context)
    price_minor = _int(raw, "price_cents", context, 0)
    currency = _text(raw, "currency", context)
    if section_type == "GENERAL":  # la sección es una zona: capacity = available al proyectar
        capacity = _int(raw, "capacity", context, 0)
        return ProjectedSection(section_id, "GENERAL", price_minor, currency, capacity=capacity)
    raw_seats = _field(raw, "seats", context)
    if not isinstance(raw_seats, list):
        raise InvalidCatalogEvent(f"{context}: seats debe ser una lista")
    seats = tuple(
        ProjectedSeat(_uuid(seat, "seat_id", f"{context}.seats"), _text(seat, "row", f"{context}.seats"),
                      _int(seat, "number", f"{context}.seats", 1))
        for seat in raw_seats
    )
    return ProjectedSection(section_id, "NUMBERED", price_minor, currency, seats=seats)


def parse_catalog_event(envelope: dict) -> CatalogEvent:
    event_type = _field(envelope, "type", "envelope")
    occurred_at = _occurred_at(envelope)
    payload = _field(envelope, "payload", "envelope")
    event_id = _uuid(payload, "event_id", event_type)
    if event_type == PUBLISHED:
        raw_sections = _field(payload, "sections", event_type)
        if not isinstance(raw_sections, list) or not raw_sections:
            raise InvalidCatalogEvent(f"{event_type}: sections debe ser una lista no vacía")
        return PublishedEvent(
            event_id,
            occurred_at,
            tuple(_section(s, i) for i, s in enumerate(raw_sections)),
            _optional_bool(payload, "requires_queue", event_type),
            _optional_datetime(payload, "starts_at", event_type),
        )
    if event_type == CANCELLED:
        return CancelledEvent(event_id, occurred_at)
    if event_type == UPDATED:
        return UpdatedEvent(
            event_id,
            occurred_at,
            _optional_bool(payload, "requires_queue", event_type),
            _optional_datetime(payload, "starts_at", event_type),
        )
    if event_type == CAPACITY_CHANGED:
        section_id = _uuid(payload, "section_id", event_type)
        new_capacity = _int(payload, "new_capacity", event_type, 0)
        return CapacityChangedEvent(event_id, section_id, new_capacity, occurred_at)
    raise InvalidCatalogEvent(f"Tipo de evento de Catalog no soportado: {event_type!r}")

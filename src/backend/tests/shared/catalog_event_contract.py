"""Contrato de los eventos de Catalog (spec `catalog-event-relay`), compartido por los tests del productor (Catalog)
y del consumidor (Ticketing, futuro Recommendation).

Valida los campos requeridos y sus tipos, e ignora los campos adicionales: v1 evoluciona solo de forma aditiva."""

import json
import uuid
from datetime import datetime

from tests.shared.envelope_contract import assert_valid_envelope

MAX_ENVELOPE_BYTES = 2 * 1024 * 1024  # techo de design D3 (4 secciones x 5.000 asientos)

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY_CHANGED = "catalog.section.capacity_changed.v1"
CATALOG_EVENT_TYPES = (PUBLISHED, CANCELLED, UPDATED, CAPACITY_CHANGED)

_SECTION_TYPES = {"NUMBERED", "GENERAL"}


def _require(payload: dict, fields: list[str], context: str) -> None:
    for name in fields:
        assert name in payload, f"{context}: falta el campo requerido {name!r}"


def _assert_aware_datetime(value, field: str, context: str) -> None:
    assert isinstance(value, str), f"{context}: {field} debe ser texto ISO 8601"
    assert datetime.fromisoformat(value).tzinfo is not None, f"{context}: {field} sin zona horaria (se espera UTC)"


def _assert_uuid(value, field: str, context: str) -> None:
    assert isinstance(value, str), f"{context}: {field} debe ser un UUID en texto"
    uuid.UUID(value)


def _assert_event_snapshot(payload: dict, expected_status: str | None, context: str) -> None:
    _require(payload, ["event_id", "title", "category", "owner_id", "participants", "starts_at", "status"], context)
    _assert_uuid(payload["event_id"], "event_id", context)
    _assert_uuid(payload["owner_id"], "owner_id", context)
    assert isinstance(payload["title"], str) and payload["title"], f"{context}: title vacío"
    assert isinstance(payload["category"], str) and payload["category"], f"{context}: category vacío"
    assert isinstance(payload["participants"], list), f"{context}: participants debe ser una lista"
    for participant in payload["participants"]:
        _require(participant, ["name", "role"], f"{context}.participants")
    _assert_aware_datetime(payload["starts_at"], "starts_at", context)
    if expected_status is not None:
        assert payload["status"] == expected_status, f"{context}: status debe ser {expected_status!r}, no {payload['status']!r}"


def _assert_event_detail(payload: dict, context: str) -> None:
    """Campos agregados a v1 de forma aditiva (published y updated): `description` puede ser vacía; `venue_city`, no; `requires_queue` es booleano (ADR 003)."""
    _require(payload, ["description", "venue_city", "requires_queue"], context)
    assert isinstance(payload["requires_queue"], bool), f"{context}: requires_queue debe ser booleano"
    assert isinstance(payload["description"], str), f"{context}: description debe ser texto"
    assert isinstance(payload["venue_city"], str) and payload["venue_city"], f"{context}: venue_city vacío"


def _assert_section(section: dict, context: str) -> None:
    _require(
        section,
        ["section_id", "name", "section_type", "price_cents", "currency", "capacity", "max_per_order"],
        context,
    )
    _assert_uuid(section["section_id"], "section_id", context)
    assert section["section_type"] in _SECTION_TYPES, f"{context}: section_type inválido {section['section_type']!r}"
    assert isinstance(section["price_cents"], int) and section["price_cents"] >= 0
    assert isinstance(section["capacity"], int) and section["capacity"] >= 1
    if section["section_type"] == "NUMBERED":
        assert "seats" in section, f"{context}: una sección NUMBERED requiere seats"
        for seat in section["seats"]:
            _require(seat, ["seat_id", "row", "number"], f"{context}.seats")
            _assert_uuid(seat["seat_id"], "seat_id", context)
        assert len(section["seats"]) == section["capacity"], f"{context}: capacity debe igualar la cantidad de seats"
    else:
        assert "seats" not in section, f"{context}: una sección GENERAL no lleva seats"


def _published(payload: dict, context: str) -> None:
    _assert_event_snapshot(payload, "PUBLISHED", context)
    _assert_event_detail(payload, context)
    _require(payload, ["published_at", "sections"], context)
    _assert_aware_datetime(payload["published_at"], "published_at", context)
    assert payload["sections"], f"{context}: sections vacío"
    for section in payload["sections"]:
        _assert_section(section, f"{context}.sections")


def _cancelled(payload: dict, context: str) -> None:
    _assert_event_snapshot(payload, "CANCELLED", context)
    _require(payload, ["previous_status", "cancelled_at"], context)
    _assert_aware_datetime(payload["cancelled_at"], "cancelled_at", context)


def _updated(payload: dict, context: str) -> None:
    _assert_event_snapshot(payload, None, context)
    _assert_event_detail(payload, context)
    _require(payload, ["changed_fields"], context)
    assert payload["changed_fields"], f"{context}: changed_fields no puede estar vacío"


def _capacity_changed(payload: dict, context: str) -> None:
    _require(payload, ["event_id", "section_id", "previous_capacity", "new_capacity"], context)
    _assert_uuid(payload["event_id"], "event_id", context)
    _assert_uuid(payload["section_id"], "section_id", context)
    assert payload["new_capacity"] >= 1


_VALIDATORS = {PUBLISHED: _published, CANCELLED: _cancelled, UPDATED: _updated, CAPACITY_CHANGED: _capacity_changed}


def assert_valid_catalog_payload(event_type: str, payload: dict) -> None:
    """Valida el payload del evento; falla con un mensaje que nombra el campo faltante o inválido."""
    assert event_type in _VALIDATORS, f"tipo de evento de Catalog desconocido: {event_type}"
    _VALIDATORS[event_type](payload, event_type)


def assert_valid_catalog_envelope(envelope: dict) -> None:
    """Envelope de D9 + payload del tipo indicado."""
    assert_valid_envelope(envelope, "catalog")
    assert_valid_catalog_payload(envelope["type"], envelope["payload"])


def compact_size(envelope: dict) -> int:
    return len(json.dumps(envelope, separators=(",", ":")).encode())


def assert_payload_size(envelope: dict, max_bytes: int = MAX_ENVELOPE_BYTES) -> int:
    """El envelope serializado en JSON compacto no supera el techo (design D3). Devuelve el tamaño."""
    size = compact_size(envelope)
    assert size < max_bytes, f"envelope de {size} B supera el techo de {max_bytes / 1024 / 1024:.0f} MiB"
    return size

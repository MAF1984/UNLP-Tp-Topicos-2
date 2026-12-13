"""Ejemplos de los eventos de Catalog, usados por los tests del productor y del consumidor."""

import copy
import uuid

EVENT_ID = "11111111-1111-4111-8111-111111111111"
OWNER_ID = "22222222-2222-4222-8222-222222222222"
NUMBERED_SECTION_ID = "33333333-3333-4333-8333-333333333333"
GENERAL_SECTION_ID = "44444444-4444-4444-8444-444444444444"
STARTS_AT = "2027-03-20T22:00:00+00:00"
OCCURRED_AT = "2026-12-01T12:00:00+00:00"

_PARTICIPANTS = [{"name": "Los Rockeros", "role": "ARTIST"}, {"name": "Banda Invitada", "role": "SUPPORT"}]


def seat_id(index: int) -> str:
    return str(uuid.UUID(int=(0xA << 120) + index))


def _detail() -> dict:
    """Campos de detalle que llevan published y updated (no cancelled)."""
    return {"description": "Festival de rock con bandas invitadas", "venue_city": "La Plata", "requires_queue": False}


def _snapshot(status: str) -> dict:
    return {
        "event_id": EVENT_ID,
        "title": "Rock Fest",
        "category": "MUSIC",
        "owner_id": OWNER_ID,
        "participants": copy.deepcopy(_PARTICIPANTS),
        "starts_at": STARTS_AT,
        "status": status,
    }


def published_payload() -> dict:
    """Evento mixto: una sección NUMBERED de 3 asientos y una GENERAL de capacidad 500."""
    return {
        **_snapshot("PUBLISHED"),
        **_detail(),
        "published_at": OCCURRED_AT,
        "sections": [
            {
                "section_id": NUMBERED_SECTION_ID,
                "name": "Platea",
                "section_type": "NUMBERED",
                "price_cents": 150000,
                "currency": "ARS",
                "capacity": 3,
                "max_per_order": 3,
                "seats": [{"seat_id": seat_id(n), "row": "A", "number": n} for n in (1, 2, 3)],
            },
            {
                "section_id": GENERAL_SECTION_ID,
                "name": "Campo",
                "section_type": "GENERAL",
                "price_cents": 80000,
                "currency": "ARS",
                "capacity": 500,
                "max_per_order": 8,
            },
        ],
    }


def max_published_payload(sections: int = 4, seats_per_section: int = 5000) -> dict:
    """Peor caso de design D3: 4 secciones NUMBERED de 5.000 asientos."""
    payload = {**_snapshot("PUBLISHED"), **_detail()}
    payload["published_at"] = OCCURRED_AT
    payload["sections"] = [
        {
            "section_id": str(uuid.UUID(int=(0xB << 120) + s)),
            "name": f"Sector {s}",
            "section_type": "NUMBERED",
            "price_cents": 100000,
            "currency": "ARS",
            "capacity": seats_per_section,
            "max_per_order": 6,
            "seats": [
                {"seat_id": seat_id(s * seats_per_section + n), "row": f"R{n // 100}", "number": n % 100 + 1}
                for n in range(seats_per_section)
            ],
        }
        for s in range(sections)
    ]
    return payload


def cancelled_payload() -> dict:
    return {**_snapshot("CANCELLED"), "previous_status": "PUBLISHED", "cancelled_at": OCCURRED_AT}


def updated_payload() -> dict:
    return {**_snapshot("PUBLISHED"), **_detail(), "title": "Rock Fest 2027", "changed_fields": ["title"]}


def capacity_changed_payload() -> dict:
    return {"event_id": EVENT_ID, "section_id": GENERAL_SECTION_ID, "previous_capacity": 500, "new_capacity": 650}


_FACTORIES = {
    "catalog.event.published.v1": published_payload,
    "catalog.event.cancelled.v1": cancelled_payload,
    "catalog.event.updated.v1": updated_payload,
    "catalog.section.capacity_changed.v1": capacity_changed_payload,
}
ALL_SAMPLES = _FACTORIES


def envelope_for(event_type: str, payload: dict | None = None, *, message_id: str | None = None,
                 occurred_at: str = OCCURRED_AT) -> dict:
    """Envelope de D9 con el payload de ejemplo del tipo (o el indicado)."""
    return {
        "message_id": message_id or str(uuid.uuid4()),
        "type": event_type,
        "version": 1,
        "occurred_at": occurred_at,
        "trace_id": uuid.uuid4().hex,
        "aggregate_id": EVENT_ID,
        "payload": payload if payload is not None else _FACTORIES[event_type](),
    }

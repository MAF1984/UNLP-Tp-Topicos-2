"""Datos y ayudas compartidos por los tests del flujo de compra."""

import time
import uuid
from datetime import UTC, datetime, timedelta

EVENT_ID = "11111111-1111-4111-8111-111111111111"
SECTION_NUM = "33333333-3333-4333-8333-333333333333"
SECTION_GEN = "44444444-4444-4444-8444-444444444444"
HOLD_ID = "55555555-5555-4555-8555-555555555555"
ORDER_ID = "66666666-6666-4666-8666-666666666666"
TITLE = "Festival de Jazz de La Plata"

# Asientos A1..A3 y B1..B3 con ids estables
SEAT_ID = {f"{row}{n}": f"a0000000-0000-4000-8000-{i:012d}" for i, (row, n) in enumerate(
    ((r, n) for r in "AB" for n in range(1, 4)), start=1)}


def iso(seconds_from_now: float) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds_from_now)).strftime("%Y-%m-%dT%H:%M:%SZ")


def event_payload(**extra):
    base = {
        "id": EVENT_ID, "owner_id": "22222222-2222-4222-8222-222222222222", "title": TITLE,
        "description": "Una noche de jazz", "category": "Música", "status": "PUBLISHED",
        "starts_at": "2027-03-01T20:00:00Z", "ends_at": "2027-03-01T23:00:00Z",
        "venue": {"name": "Teatro Coliseo", "address": "Calle 1 N° 100", "city": "La Plata"},
        "participants": [],
        "sections": [
            {"id": SECTION_NUM, "event_id": EVENT_ID, "name": "Platea Baja", "section_type": "NUMBERED",
             "price_cents": 1500000, "currency": "ARS", "capacity": 6, "max_per_order": 6},
            {"id": SECTION_GEN, "event_id": EVENT_ID, "name": "Campo", "section_type": "GENERAL",
             "price_cents": 500000, "currency": "ARS", "capacity": 500, "max_per_order": 8},
        ],
    }
    return {**base, **extra}


def seats_payload():
    return [
        {"id": sid, "section_id": SECTION_NUM, "row_label": label[0], "seat_number": int(label[1:]),
         "coord_x": int(label[1:]), "coord_y": 1}
        for label, sid in SEAT_ID.items()
    ]


def configure_event(fake, **extra):
    fake.responses["get_event"] = event_payload(**extra)
    fake.responses["list_seats"] = seats_payload()


def hold_response(version=1, held_until=None, hold_id=HOLD_ID):
    return {"hold_id": hold_id, "event_id": EVENT_ID, "status": "HELD", "held_until": held_until or iso(600),
            "extension_count": 0, "version": version}


def selection_form(key=None, seats=("A1", "B2"), zone_quantity=None):
    """Datos del formulario de selección tal como los envía el navegador."""
    data = {"idempotency_key": key or str(uuid.uuid4()), "seat": [SEAT_ID[s] for s in seats]}
    if zone_quantity is not None:
        data[f"zone_{SECTION_GEN}"] = str(zone_quantity)
    return data


def stored_hold(**overrides):
    """Hold activo tal como lo guarda la web en la sesión."""
    hold = {
        "hold_id": HOLD_ID, "version": 1, "held_until": iso(600), "event_id": EVENT_ID, "event_title": TITLE,
        "currency": "ARS", "total_cents": 4500000,
        "lines": [
            {"label": "Platea Baja, fila A, asiento 1", "quantity": 1, "unit_price_cents": 1500000},
            {"label": "Platea Baja, fila B, asiento 2", "quantity": 1, "unit_price_cents": 1500000},
            {"label": "Campo", "quantity": 3, "unit_price_cents": 500000},
        ],
        "labels": {
            "seat": {SEAT_ID["A1"]: "Platea Baja, fila A, asiento 1", SEAT_ID["B2"]: "Platea Baja, fila B, asiento 2"},
            "zone": {SECTION_GEN: "Campo"},
        },
        "order_id": None,
    }
    return {**hold, **overrides}


def put_hold(client, **overrides):
    with client.session_transaction() as sess:
        sess["active_hold"] = stored_hold(**overrides)


def session_value(client, key, default=None):
    with client.session_transaction() as sess:
        return sess.get(key, default)


def put_order_record(client, order_id=ORDER_ID, created_ago=5, labels=None, **overrides):
    record = {
        "order_id": order_id, "event_id": EVENT_ID, "event_title": TITLE, "created_at": time.time() - created_ago,
        "labels": labels or stored_hold()["labels"],
    }
    with client.session_transaction() as sess:
        sess["orders"] = [*sess.get("orders", []), {**record, **overrides}]
    return record


def order_payload(status="PENDING_PAYMENT", order_id=ORDER_ID, **extra):
    base = {"order_id": order_id, "hold_id": HOLD_ID, "status": status, "total_minor": 4500000, "currency": "ARS",
            "version": 1}
    return {**base, **extra}

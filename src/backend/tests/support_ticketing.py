"""Soporte de los tests de Ticketing: eventos D3, atajos HTTP, SQL de verificación.

IMPORTANTE: nada de lo que todavía no existe (catalog_seed_fake, PaymentsClient, expiration_service)
se importa al nivel del módulo: se importa dentro de las funciones, para que el rojo sea un FAILED
legible en el test y no un error de colección que aborte el archivo.
"""

import hashlib
import json
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

# Los tests de Ticketing se omiten en Payments y en el CI del gateway.
only_ticketing = pytest.mark.skipif(
    os.getenv("SERVICE_NAME") != "ticketing", reason="Tests del servicio Ticketing (SERVICE_NAME=ticketing)"
)

USER_A = "00000000-0000-0000-0000-00000000000a"
USER_B = "00000000-0000-0000-0000-00000000000b"


# --------------------------------------------------------------------------- eventos (D3)
@dataclass
class SeededEvent:
    message: dict
    event_id: str
    seats: dict[str, str] = field(default_factory=dict)  # "A1" -> seat_id
    zones: dict[str, str] = field(default_factory=dict)  # nombre -> section_id (= zone_id)


def make_event(seats: tuple[str, ...] = (), zones: dict[str, int] | None = None) -> SeededEvent:
    """Arma el mensaje `catalog.event.published.v1` (D3) con asientos numerados y/o zonas generales."""
    event_id = str(uuid.uuid4())
    sections = []
    seat_ids: dict[str, str] = {}
    if seats:
        seat_rows = []
        for label in seats:
            seat_ids[label] = str(uuid.uuid4())
            seat_rows.append({"seat_id": seat_ids[label], "row": label[0], "number": int(label[1:])})
        sections.append(
            {"section_id": str(uuid.uuid4()), "type": "NUMBERED", "price_minor": 150000, "seats": seat_rows}
        )
    zone_ids: dict[str, str] = {}
    for name, capacity in (zones or {}).items():
        zone_ids[name] = str(uuid.uuid4())
        sections.append(
            {"section_id": zone_ids[name], "type": "GENERAL", "price_minor": 80000, "capacity": capacity}
        )
    message = {
        "message_id": str(uuid.uuid4()),
        "type": "catalog.event.published.v1",
        "version": 1,
        "occurred_at": "2026-11-23T12:00:00Z",
        "trace_id": str(uuid.uuid4()),
        "payload": {
            "event_id": event_id,
            "owner_id": str(uuid.uuid4()),
            "currency": "ARS",
            "limits": {"max_seats_per_order": 6, "max_zone_qty_per_order": 8},
            "hold_ttl_seconds": 600,
            "sections": sections,
        },
    }
    return SeededEvent(message=message, event_id=event_id, seats=seat_ids, zones=zone_ids)


async def seed_event(engine, event: SeededEvent) -> SeededEvent:
    """Siembra el inventario con el adaptador fake de Catalog (tarea 5.6)."""
    from app.infrastructure.adapters.catalog_seed_fake import seed_catalog_event

    await seed_catalog_event(engine, event.message)
    return event


# --------------------------------------------------------------------------- HTTP
@asynccontextmanager
async def open_client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        c.app = app
        yield c


def assert_error(resp, status: int, code: str) -> None:
    """Verifica primero el `code` del cuerpo uniforme (un 404 de ruta inexistente NO lo satisface)."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    assert isinstance(body, dict) and body.get("code") == code, (
        f"se esperaba el error {code} ({status}); respuesta: {resp.status_code} {resp.text[:200]}"
    )
    assert resp.status_code == status, f"{code}: se esperaba HTTP {status}, llegó {resp.status_code}"
    assert body.get("request_id"), "el cuerpo de error debe incluir request_id"


def hold_payload(event: SeededEvent, seats: tuple[str, ...] = (), zones: dict[str, int] | None = None) -> dict:
    payload: dict = {"event_id": event.event_id}
    if seats:
        payload["seat_ids"] = [event.seats[s] for s in seats]
    if zones:
        payload["zones"] = [{"section_id": event.zones[z], "quantity": q} for z, q in zones.items()]
    return payload


async def post_hold(client, payload: dict, key: str | None = None):
    return await client.post("/holds", json=payload, headers={"Idempotency-Key": key or str(uuid.uuid4())})


async def post_order(client, hold_id: str, key: str | None = None):
    return await client.post("/orders", json={"hold_id": hold_id}, headers={"Idempotency-Key": key or str(uuid.uuid4())})


# --------------------------------------------------------------------------- SQL de verificación
async def scalar(engine, sql: str, **params):
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def active_allocations(engine, seat_id: str) -> int:
    return await scalar(
        engine, "SELECT count(*) FROM seat_allocation WHERE seat_id = :s AND status IN ('HELD','SOLD')", s=seat_id
    )


async def zone_available(engine, zone_id: str) -> int:
    return await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=zone_id)


async def insert_allocation(
    engine, *, event_id: str, seat_id: str, status: str, held_until: datetime, user_id: str = USER_B
) -> str:
    """Siembra a mano un hold + una asignación de asiento (columnas de D4). Devuelve el hold_id."""
    hold_id = str(uuid.uuid4())
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version) "
                "VALUES (:h, :u, :e, :st, :t, 0, 1)"
            ),
            {"h": hold_id, "u": user_id, "e": event_id, "st": status, "t": held_until},
        )
        await conn.execute(
            text(
                "INSERT INTO seat_allocation (hold_id, event_id, seat_id, status, held_until) "
                "VALUES (:h, :e, :s, :st, :t)"
            ),
            {"h": hold_id, "e": event_id, "s": seat_id, "st": status, "t": held_until},
        )
    return hold_id


def canonical_request_hash(method: str, route: str, body: dict) -> str:
    """Hash de la solicitud según D6: SHA-256 del JSON canónico más los parámetros de ruta.

    Supuesto de contrato de los tests (a fijar en 6.2): sha256(json canónico + "|" + método + "|" + ruta).
    """
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{canonical}|{method}|{route}".encode()).hexdigest()


async def insert_in_progress_key(engine, *, user_id: str, key: str, route: str, body: dict, locked_until: datetime):
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO idempotency_key (user_id, method, route, key, request_hash, status, locked_until, created_at) "
                "VALUES (:u, 'POST', :r, :k, :h, 'IN_PROGRESS', :l, :l)"
            ),
            {"u": user_id, "r": route, "k": key, "h": canonical_request_hash("POST", route, body), "l": locked_until},
        )


# --------------------------------------------------------------------------- Payments fake
def make_fake_payments_client():
    """`FakePaymentsClient` contador y guionable (tarea 4.2). Hoy falla: el puerto `PaymentsClient` no existe."""
    from app.application.ports import PaymentsClient

    class FakePaymentsClient(PaymentsClient):
        def __init__(self):
            self.calls = 0
            self.circuit_open = False  # simula el Circuit Breaker abierto (se consulta antes de persistir)

        async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
            self.calls += 1
            return {"payment_id": str(uuid.uuid4()), "status": "SUCCEEDED"}

    return FakePaymentsClient()

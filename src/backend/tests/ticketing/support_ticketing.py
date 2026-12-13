"""Soporte de los tests de Ticketing: eventos D3, atajos HTTP, SQL de verificación.

IMPORTANTE: nada de lo que todavía no existe (PaymentsClient, expiration_service)
se importa al nivel del módulo: se importa dentro de las funciones, para que el rojo sea un FAILED
legible en el test y no un error de colección que aborte el archivo.
"""

import hashlib
import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests.shared.jwt_factory import TestJWTFactory

USER_A = "00000000-0000-0000-0000-00000000000a"
USER_B = "00000000-0000-0000-0000-00000000000b"


# --------------------------------------------------------------------------- eventos (D3)
@dataclass
class SeededEvent:
    message: dict
    event_id: str
    seats: dict[str, str] = field(default_factory=dict)  # "A1" -> seat_id
    zones: dict[str, str] = field(default_factory=dict)  # nombre -> section_id (= zone_id)


def make_event(
    seats: tuple[str, ...] = (), zones: dict[str, int] | None = None, requires_queue: bool = False
) -> SeededEvent:
    """Arma el envelope `catalog.event.published.v1` (contrato de Catalog) con asientos numerados y/o zonas generales."""
    event_id = str(uuid.uuid4())
    sections = []
    seat_ids: dict[str, str] = {}
    if seats:
        seat_rows = []
        for label in seats:
            seat_ids[label] = str(uuid.uuid4())
            seat_rows.append({"seat_id": seat_ids[label], "row": label[0], "number": int(label[1:])})
        sections.append({
            "section_id": str(uuid.uuid4()), "name": "Platea", "section_type": "NUMBERED", "price_cents": 150000,
            "currency": "ARS", "capacity": len(seat_rows), "max_per_order": 6, "seats": seat_rows,
        })
    zone_ids: dict[str, str] = {}
    for name, capacity in (zones or {}).items():
        zone_ids[name] = str(uuid.uuid4())
        sections.append({
            "section_id": zone_ids[name], "name": name, "section_type": "GENERAL", "price_cents": 80000,
            "currency": "ARS", "capacity": capacity, "max_per_order": 8,
        })
    message = {
        "message_id": str(uuid.uuid4()),
        "type": "catalog.event.published.v1",
        "version": 1,
        "occurred_at": "2026-11-23T12:00:00+00:00",
        "trace_id": str(uuid.uuid4()),
        "aggregate_id": event_id,
        "payload": {
            "event_id": event_id,
            "title": "Evento de prueba",
            "category": "MUSIC",
            "owner_id": str(uuid.uuid4()),
            "participants": [],
            "starts_at": "2027-03-20T22:00:00+00:00",
            "status": "PUBLISHED",
            "requires_queue": requires_queue,
            "published_at": "2026-11-23T12:00:00+00:00",
            "sections": sections,
        },
    }
    return SeededEvent(message=message, event_id=event_id, seats=seat_ids, zones=zone_ids)


async def seed_event(engine, event: SeededEvent) -> SeededEvent:
    """Proyecta el inventario con el CatalogEventsHandler real (el mismo camino que en producción)."""
    from ticketing_app.application.catalog_events_handler import CONSUMER, CatalogEventsHandler
    from ticketing_app.application.event_consumer import process_event
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    await process_event(lambda: PostgresUnitOfWork(engine), event.message, CONSUMER, CatalogEventsHandler().handle)
    return event


# --------------------------------------------------------------------------- identidad (JWT ES256 de Identity)
JWT_FACTORY = TestJWTFactory()  # un par de claves por proceso de tests; su JWKS lo sirve el verificador de los tests


def bearer(user: str = USER_A, role: str = "client", **claims) -> dict[str, str]:
    """Header Authorization con un JWT ES256 firmado por la fábrica de pruebas (kid, iss y aud válidos por defecto)."""
    return {"Authorization": f"Bearer {JWT_FACTORY.mint(sub=user, role=role, **claims)}"}


def make_test_token_verifier():
    """Verificador real (JWKSVerifier) cuyo JWKS sale de la fábrica de pruebas, sin red."""
    from ticketing_app.infrastructure.adapters.jwks_verifier import JWKSVerifier

    async def fetch_jwks() -> dict:
        return JWT_FACTORY.jwks()

    return JWKSVerifier(jwks_fetcher=fetch_jwks, issuer=JWT_FACTORY.issuer, audience=JWT_FACTORY.audience)


# --------------------------------------------------------------------------- HTTP
@asynccontextmanager
async def open_client(app, user: str | None = USER_A):
    """Cliente HTTP de la app; por defecto autenticado como el usuario A (user=None: sin Authorization)."""
    headers = bearer(user) if user else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as c:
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
    """`FakePaymentsClient` contador y guionable (tarea 4.2), importado de forma diferida."""
    from tests.ticketing.fakes_ticketing import FakePaymentsClient

    return FakePaymentsClient()

"""Tarea 5.5: rutas de holds, envelope de error, identidad por headers (D2) y propiedad por usuario."""

import uuid

import pytest

from tests.support_ticketing import (
    USER_A,
    USER_B,
    assert_error,
    hold_payload,
    make_event,
    only_ticketing,
    open_client,
    post_hold,
    seed_event,
)

pytestmark = only_ticketing


def headers(user=USER_A, role="CUSTOMER"):
    return {"X-User-Id": user, "X-User-Role": role}


@pytest.fixture
def header_app(make_app):
    from app.infrastructure.adapters.identity_header import HeaderIdentityAdapter

    return make_app(identity=HeaderIdentityAdapter())


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{}, {"X-User-Id": "no-uuid", "X-User-Role": "CUSTOMER"}, {"X-User-Id": USER_A}])
async def test_sin_identidad_valida_responde_401(header_app, bad):
    """
    GIVEN el adaptador de identidad por headers (runtime)
    WHEN faltan los headers o el X-User-Id no es UUID o falta el rol
    THEN responde 401 UNAUTHENTICATED con el envelope uniforme
    """
    async with open_client(header_app) as client:
        resp = await client.post("/holds", json={"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}, headers=bad)
    assert_error(resp, 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ADMIN", "EVENT_OWNER"])
async def test_rol_distinto_de_cliente_responde_403(header_app, role):
    """
    GIVEN un usuario con rol {role}
    WHEN intenta crear un hold
    THEN responde 403 FORBIDDEN (solo los clientes compran, ADR 010)
    """
    async with open_client(header_app) as client:
        resp = await client.post(
            "/holds", json={"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]},
            headers={**headers(role=role), "Idempotency-Key": str(uuid.uuid4())},
        )
    assert_error(resp, 403, "FORBIDDEN")


@pytest.mark.asyncio
async def test_crear_y_liberar_con_headers_de_identidad_y_propiedad(header_app, engine):
    """
    GIVEN un hold de Alice creado con headers de identidad
    WHEN Bob intenta liberarlo, y luego Alice lo libera sin If-Match y con If-Match correcto
    THEN Bob recibe 404 HOLD_NOT_FOUND; sin If-Match 422 IF_MATCH_REQUIRED; con If-Match 1 recibe 200 RELEASED
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(header_app) as client:
        created = await client.post(
            "/holds", json=hold_payload(event, seats=("A1",)), headers={**headers(), "Idempotency-Key": str(uuid.uuid4())}
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["status"] == "HELD" and body["version"] == 1 and body["extension_count"] == 0
        assert created.headers["x-request-id"]

        assert_error(await client.delete(f"/holds/{body['hold_id']}", headers={**headers(USER_B), "If-Match": "1"}),
                     404, "HOLD_NOT_FOUND")
        assert_error(await client.delete(f"/holds/{body['hold_id']}", headers=headers()), 422, "IF_MATCH_REQUIRED")
        released = await client.delete(f"/holds/{body['hold_id']}", headers={**headers(), "If-Match": "1"})
    assert released.status_code == 200 and released.json()["status"] == "RELEASED" and released.json()["version"] == 2


@pytest.mark.asyncio
async def test_cuerpo_invalido_y_hold_vacio_responden_422_con_envelope(client):
    """
    GIVEN un cuerpo sin event_id y otro sin asientos ni zonas
    WHEN se envía POST /holds
    THEN ambos responden 422 VALIDATION_ERROR con el envelope uniforme
    """
    assert_error(await post_hold(client, {"seat_ids": [str(uuid.uuid4())]}), 422, "VALIDATION_ERROR")
    assert_error(await post_hold(client, {"event_id": str(uuid.uuid4())}), 422, "VALIDATION_ERROR")

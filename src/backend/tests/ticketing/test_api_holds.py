"""Tarea 5.5: rutas de holds, envelope de error, identidad por JWT (ADR 010) y propiedad por usuario."""

import uuid

import pytest

from tests.ticketing.support_ticketing import (
    JWT_FACTORY,
    USER_A,
    USER_B,
    assert_error,
    bearer,
    hold_payload,
    make_event,
    open_client,
    post_hold,
    scalar,
    seed_event,
)

HOLD_BODY = {"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer no.es.un-jwt"},
        # el ruteo anterior (headers del Gateway) ya no autentica a nadie: solo vale el JWT
        {"X-User-Id": USER_A, "X-User-Role": "client"},
    ],
)
async def test_sin_un_jwt_valido_responde_401(make_app, bad):
    """
    GIVEN Ticketing con su verificador de JWT
    WHEN falta Authorization, no es Bearer, el token está vacío o malformado, o solo llegan X-User-* sin token
    THEN responde 401 UNAUTHENTICATED con el envelope uniforme
    """
    async with open_client(make_app(), user=None) as client:
        resp = await client.post("/holds", json=HOLD_BODY, headers={**bad, "Idempotency-Key": str(uuid.uuid4())})
    assert_error(resp, 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        {"exp_offset": -3600},  # vencido
        {"iss": "otro-emisor"},
        {"aud": "otra-audiencia"},
        {"alg": "HS256"},  # firmado con un secreto simétrico
        {"alg": "none"},  # sin firma
        {"kid": "kid-desconocido"},
        {"sub": "no-es-uuid"},
    ],
)
async def test_un_jwt_invalido_responde_401(make_app, claims):
    """GIVEN un token vencido, de otro emisor o audiencia, con alg débil, kid desconocido o sub no UUID WHEN se crea un hold THEN 401"""
    async with open_client(make_app(), user=None) as client:
        user = claims.pop("sub", USER_A)
        resp = await client.post("/holds", json=HOLD_BODY, headers={**bearer(user, **claims), "Idempotency-Key": str(uuid.uuid4())})
    assert_error(resp, 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "event_owner"])
async def test_rol_distinto_de_client_responde_403(make_app, role):
    """
    GIVEN un JWT válido con rol {role}
    WHEN intenta crear un hold
    THEN responde 403 FORBIDDEN (solo el rol client compra, ADR 010)
    """
    async with open_client(make_app(), user=None) as client:
        resp = await client.post("/holds", json=HOLD_BODY, headers={**bearer(role=role), "Idempotency-Key": str(uuid.uuid4())})
    assert_error(resp, 403, "FORBIDDEN")


@pytest.mark.asyncio
async def test_un_rol_desconocido_responde_401(make_app):
    """GIVEN un JWT válido con un rol que Identity no define WHEN se crea un hold THEN 401 (no se adivina un rol)"""
    async with open_client(make_app(), user=None) as client:
        resp = await client.post("/holds", json=HOLD_BODY, headers={**bearer(role="superuser"), "Idempotency-Key": str(uuid.uuid4())})
    assert_error(resp, 401, "UNAUTHENTICATED")


@pytest.mark.asyncio
async def test_los_headers_x_user_se_ignoran_la_identidad_sale_del_jwt(make_app, engine):
    """
    GIVEN un JWT de Alice y headers X-User-Id / X-User-Role de Bob con rol admin
    WHEN se crea un hold
    THEN el hold es de Alice (el JWT) y los X-User-* no cambian nada
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app(), user=None) as client:
        resp = await client.post(
            "/holds", json=hold_payload(event, seats=("A1",)),
            headers={**bearer(USER_A), "X-User-Id": USER_B, "X-User-Role": "admin", "Idempotency-Key": str(uuid.uuid4())},
        )
        assert resp.status_code == 201, resp.text
    assert await scalar(engine, "SELECT user_id::text FROM hold WHERE hold_id = :h", h=resp.json()["hold_id"]) == USER_A


@pytest.mark.asyncio
async def test_si_identity_no_responde_y_no_hay_claves_en_cache_responde_503(make_app):
    """
    GIVEN un verificador sin claves en caché cuyo JWKS no se puede obtener
    WHEN llega un token con firma válida
    THEN responde 503 IDENTITY_UNAVAILABLE (no 401: el token no está probado inválido)
    """
    import httpx

    from ticketing_app.infrastructure.adapters.jwks_verifier import JWKSVerifier

    async def down() -> dict:
        raise httpx.ConnectError("Identity caído")

    app = make_app(token_verifier=JWKSVerifier(jwks_fetcher=down, issuer=JWT_FACTORY.issuer, audience=JWT_FACTORY.audience))
    async with open_client(app, user=None) as client:
        resp = await client.post("/holds", json=HOLD_BODY, headers={**bearer(), "Idempotency-Key": str(uuid.uuid4())})
    assert_error(resp, 503, "IDENTITY_UNAVAILABLE")


@pytest.mark.asyncio
async def test_crear_y_liberar_con_jwt_y_propiedad(make_app, engine):
    """
    GIVEN un hold de Alice creado con su JWT
    WHEN Bob intenta liberarlo, y luego Alice lo libera sin If-Match y con If-Match correcto
    THEN Bob recibe 404 HOLD_NOT_FOUND; sin If-Match 422 IF_MATCH_REQUIRED; con If-Match 1 recibe 200 RELEASED
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app()) as client:
        created = await client.post(
            "/holds", json=hold_payload(event, seats=("A1",)), headers={"Idempotency-Key": str(uuid.uuid4())}
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["status"] == "HELD" and body["version"] == 1 and body["extension_count"] == 0
        assert created.headers["x-request-id"]

        assert_error(await client.delete(f"/holds/{body['hold_id']}", headers={**bearer(USER_B), "If-Match": "1"}),
                     404, "HOLD_NOT_FOUND")
        assert_error(await client.delete(f"/holds/{body['hold_id']}"), 422, "IF_MATCH_REQUIRED")
        released = await client.delete(f"/holds/{body['hold_id']}", headers={"If-Match": "1"})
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


@pytest.mark.asyncio
async def test_post_holds_sobre_un_evento_cancelado_responde_409_event_not_on_sale(make_app, engine):
    """
    GIVEN un evento con un asiento libre y event_sale CANCELLED
    WHEN un cliente envía POST /holds sobre ese asiento
    THEN responde 409 EVENT_NOT_ON_SALE y el asiento sigue sin asignación
    """
    from sqlalchemy import text

    event = await seed_event(engine, make_event(seats=("A1",)))
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO event_sale (event_id, status, last_event_at, updated_at) VALUES (:e, 'CANCELLED', now(), now())"),
            {"e": event.event_id},
        )
    async with open_client(make_app()) as client:
        resp = await post_hold(client, hold_payload(event, seats=("A1",)))

    assert_error(resp, 409, "EVENT_NOT_ON_SALE")
    assert await scalar(engine, "SELECT count(*) FROM hold") == 0
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation") == 0


@pytest.mark.asyncio
async def test_post_holds_sobre_un_evento_en_venta_responde_201(make_app, engine):
    from sqlalchemy import text

    event = await seed_event(engine, make_event(seats=("A1",)))
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO event_sale (event_id, status, last_event_at, updated_at) VALUES (:e, 'ON_SALE', now(), now())"),
            {"e": event.event_id},
        )
    async with open_client(make_app()) as client:
        resp = await post_hold(client, hold_payload(event, seats=("A1",)))

    assert resp.status_code == 201, resp.text

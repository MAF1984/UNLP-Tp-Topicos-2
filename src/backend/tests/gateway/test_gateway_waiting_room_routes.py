"""Rutas de la sala de espera virtual en el Gateway (spec gateway-rbac, change 12-virtual-waiting-room)."""

import uuid

import httpx
import pytest
from gateway.test_gateway_ticketing_routes import RecordingProxy, gateway_client, make_app
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.route_table import CLIENT_ONLY, ROUTE_TABLE
from shared.jwt_factory import TestJWTFactory

EVENT = str(uuid.uuid4())
QUEUE_ROUTES = [
    ("POST", f"/waiting-room/events/{EVENT}/join"),
    ("GET", f"/waiting-room/events/{EVENT}/position"),
    ("DELETE", f"/waiting-room/events/{EVENT}/position"),
]


def test_la_tabla_declara_las_tres_rutas_privadas_solo_para_client_hacia_waiting_room():
    rows = {(p.method, p.template): p for p in ROUTE_TABLE if p.upstream == "waiting-room"}

    assert set(rows) == {
        ("POST", "/waiting-room/events/{event_id}/join"),
        ("GET", "/waiting-room/events/{event_id}/position"),
        ("DELETE", "/waiting-room/events/{event_id}/position"),
    }
    assert all(not p.public and p.allowed_roles == CLIENT_ONLY for p in rows.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", QUEUE_ROUTES)
async def test_un_cliente_llega_al_waiting_room_con_su_jwt_y_la_query(method, path):
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=200)
    token = factory.mint(sub=str(uuid.uuid4()), role="client")

    async with gateway_client(make_app(factory, proxy)) as client:
        response = await client.request(method, f"{path}?x=1", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    call = proxy.calls[0]
    assert (call["upstream"], call["method"], call["path"], call["query"]) == ("waiting-room", method, path, "x=1")
    assert {k.lower(): v for k, v in call["headers"].items()}["authorization"] == f"Bearer {token}"


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", QUEUE_ROUTES)
@pytest.mark.parametrize("role,status", [(None, 401), ("admin", 403), ("event_owner", 403)])
async def test_sin_jwt_o_con_otro_rol_el_gateway_responde_sin_consultar_al_upstream(method, path, role, status):
    factory, proxy = TestJWTFactory(), RecordingProxy()
    headers = {"Authorization": f"Bearer {factory.mint(sub=str(uuid.uuid4()), role=role)}"} if role else {}

    async with gateway_client(make_app(factory, proxy)) as client:
        response = await client.request(method, path, headers=headers)

    assert response.status_code == status and proxy.calls == []


@pytest.mark.asyncio
async def test_el_token_de_admision_llega_intacto_a_ticketing_y_los_x_user_se_descartan():
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=201)
    headers = {
        "Authorization": f"Bearer {factory.mint(sub=str(uuid.uuid4()), role='client')}",
        "X-Admission-Token": "eyJ.token.firmado",
        "X-User-Id": "falsificado",
        "Idempotency-Key": str(uuid.uuid4()),
    }

    async with gateway_client(make_app(factory, proxy)) as client:
        await client.post("/holds", json={"event_id": EVENT, "seat_ids": [str(uuid.uuid4())]}, headers=headers)

    forwarded = {k.lower(): v for k, v in proxy.calls[0]["headers"].items()}
    assert proxy.calls[0]["upstream"] == "ticketing" and forwarded["x-admission-token"] == "eyJ.token.firmado"
    assert "x-user-id" not in forwarded


@pytest.mark.asyncio
async def test_el_proxy_httpx_resuelve_el_upstream_waiting_room_y_reenvia_el_retry_after():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"http://waiting-room:8004/waiting-room/events/{EVENT}/position"
        return httpx.Response(429, json={"error": {"code": "TOO_MANY_REQUESTS"}}, headers={"Retry-After": "1"})

    proxy = HttpxUpstreamProxy(transports={"waiting-room": httpx.MockTransport(handler)})

    response = await proxy.forward("waiting-room", "GET", f"/waiting-room/events/{EVENT}/position", "", {}, b"")

    assert response.status_code == 429 and {k.lower(): v for k, v in response.headers.items()}["retry-after"] == "1"


def test_el_resto_de_las_rutas_de_ticketing_y_catalog_no_cambia():
    others = {(p.method, p.template): p.upstream for p in ROUTE_TABLE if p.upstream != "waiting-room"}

    assert others[("POST", "/holds")] == "ticketing"
    assert others[("GET", "/events/{event_id}")] == "catalog"

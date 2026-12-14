"""Ticketing en el Gateway (change 03): rutas de compra solo para `client`, Authorization reenviado y X-User-* descartado."""

import uuid

import httpx
import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.infrastructure.route_table import ROUTE_TABLE
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory

HOLD_ID = str(uuid.uuid4())
ORDER_ID = str(uuid.uuid4())
PURCHASE_ROUTES = [
    ("POST", "/holds"),
    ("DELETE", f"/holds/{HOLD_ID}"),
    ("POST", "/orders"),
    ("GET", f"/orders/{ORDER_ID}"),
    ("GET", "/orders"),
]


class RecordingProxy(UpstreamProxyPort):
    def __init__(self, status_code: int = 202, headers: dict[str, str] | None = None):
        self.calls: list[dict] = []
        self._status_code = status_code
        self._headers = headers or {"content-type": "application/json"}

    async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
        self.calls.append(
            {"upstream": upstream, "method": method, "path": path, "query": query, "headers": headers, "body": body}
        )
        return ProxyResponse(status_code=self._status_code, content=b'{"ok":true}', headers=self._headers)


def make_app(factory: TestJWTFactory, proxy: UpstreamProxyPort):
    async def fetch_jwks() -> dict:
        return factory.jwks()

    verifier = JWKSVerifier(jwks_fetcher=fetch_jwks, issuer="ticketera-identity", audience="ticketera-api")
    return create_gateway_app(token_verifier=verifier, proxy=proxy)


def gateway_client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://gw")


def test_la_tabla_de_rutas_declara_las_compras_solo_para_client_hacia_ticketing():
    """
    GIVEN la tabla de rutas del Gateway
    WHEN se buscan las rutas de Ticketing
    THEN son las de compra y lectura propias: POST /holds, DELETE /holds/{hold_id}, POST /orders, GET /orders y
         GET /orders/{order_id}, privadas y solo para el rol client, más la lectura pública
         GET /events/{event_id}/availability; todas con destino ticketing y sin rutas de Payments
    """
    rows = {(p.method, p.template): p for p in ROUTE_TABLE if p.upstream == "ticketing"}
    assert set(rows) == {
        ("POST", "/holds"),
        ("DELETE", "/holds/{hold_id}"),
        ("POST", "/orders"),
        ("GET", "/orders"),
        ("GET", "/orders/{order_id}"),
        ("POST", "/refunds"),
        ("GET", "/refunds"),
        ("GET", "/refunds/{refund_id}"),
        ("POST", "/refunds/{refund_id}/approve"),
        ("POST", "/refunds/{refund_id}/reject"),
        ("GET", "/events/{event_id}/availability"),
    }
    availability = rows.pop(("GET", "/events/{event_id}/availability"))
    assert availability.public and availability.allowed_roles == frozenset()
    for key in (("GET", "/refunds"), ("GET", "/refunds/{refund_id}")):
        policy = rows.pop(key)
        assert not policy.public and policy.allowed_roles == frozenset({"client", "admin"})
    for key in (("POST", "/refunds/{refund_id}/approve"), ("POST", "/refunds/{refund_id}/reject")):
        policy = rows.pop(key)
        assert not policy.public and policy.allowed_roles == frozenset({"admin"})
    assert all(not p.public and p.allowed_roles == frozenset({"client"}) for p in rows.values())
    assert not [p for p in ROUTE_TABLE if p.upstream == "payments" or "/payments" in p.template or "webhook" in p.template]


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "path"), PURCHASE_ROUTES)
async def test_un_client_llega_a_ticketing_con_su_authorization_y_sin_x_user(method, path):
    """
    GIVEN un JWT válido con rol client y un cliente que además intenta falsificar X-User-Id y X-User-Role
    WHEN llama a una ruta de compra
    THEN el Gateway reenvía a ticketing el mismo método, ruta y query, conserva Authorization (Ticketing valida el JWT),
         Idempotency-Key e If-Match, descarta todo X-User-* y agrega X-Request-ID
    """
    factory, proxy = TestJWTFactory(), RecordingProxy()
    token = factory.mint(sub=str(uuid.uuid4()), role="client")
    async with gateway_client(make_app(factory, proxy)) as client:
        resp = await client.request(
            method, f"{path}?x=1", content=b'{"hold_id":"h"}',
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "k-1", "If-Match": "1",
                     "Content-Type": "application/json", "X-User-Id": "falso", "x-user-role": "admin"},
        )
    assert resp.status_code == 202
    call = proxy.calls[0]
    assert (call["upstream"], call["method"], call["path"], call["query"]) == ("ticketing", method, path, "x=1")
    sent = {k.lower(): v for k, v in call["headers"].items()}
    assert sent["authorization"] == f"Bearer {token}"
    assert (sent["idempotency-key"], sent["if-match"]) == ("k-1", "1")
    assert not [k for k in sent if k.startswith("x-user-")] and sent["x-request-id"]
    assert call["body"] == b'{"hold_id":"h"}'


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "event_owner"])
@pytest.mark.parametrize(("method", "path"), PURCHASE_ROUTES)
async def test_otro_rol_recibe_403_y_ticketing_no_se_entera(role, method, path):
    """GIVEN un JWT válido con rol {role} WHEN llama a una ruta de compra THEN 403 FORBIDDEN_ROLE y no se llama a Ticketing"""
    factory, proxy = TestJWTFactory(), RecordingProxy()
    async with gateway_client(make_app(factory, proxy)) as client:
        resp = await client.request(method, path, headers={"Authorization": f"Bearer {factory.mint(role=role)}"})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "FORBIDDEN_ROLE"
    assert proxy.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "path"), PURCHASE_ROUTES)
async def test_sin_token_o_con_token_invalido_recibe_401(method, path):
    """GIVEN una ruta de compra WHEN no hay token o está vencido THEN 401 UNAUTHENTICATED y no se llama a Ticketing"""
    factory, proxy = TestJWTFactory(), RecordingProxy()
    async with gateway_client(make_app(factory, proxy)) as client:
        no_token = await client.request(method, path)
        expired = await client.request(
            method, path, headers={"Authorization": f"Bearer {factory.mint(role='client', exp_offset=-3600)}"}
        )
    assert no_token.status_code == expired.status_code == 401
    assert proxy.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/payments", "/payments/abc", "/webhooks/gateway"])
async def test_las_rutas_internas_de_payments_no_se_exponen(path):
    """GIVEN las rutas internas de Payments WHEN se piden por el Gateway con un JWT client THEN 404 y no se llama a nadie"""
    factory, proxy = TestJWTFactory(), RecordingProxy()
    async with gateway_client(make_app(factory, proxy)) as client:
        resp = await client.post(path, headers={"Authorization": f"Bearer {factory.mint(role='client')}"})
    assert resp.status_code == 404 and proxy.calls == []


@pytest.mark.asyncio
async def test_el_proxy_httpx_resuelve_ticketing_desde_la_variable_de_entorno(monkeypatch):
    """
    GIVEN TICKETING_SERVICE_URL configurada
    WHEN el proxy reenvía una solicitud con destino ticketing
    THEN la envía a esa URL con Authorization intacto y devuelve la respuesta (y para identity sigue usando la suya)
    """
    monkeypatch.setenv("TICKETING_SERVICE_URL", "http://ticketing-test:9000")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"ok": True})

    proxy = HttpxUpstreamProxy(transports={"ticketing": httpx.MockTransport(handler)})
    resp = await proxy.forward("ticketing", "POST", "/orders", "a=1", {"Authorization": "Bearer t"}, b"{}")
    assert resp.status_code == 202
    assert str(seen[0].url) == "http://ticketing-test:9000/orders?a=1" and seen[0].headers["authorization"] == "Bearer t"


def test_ticketing_tiene_un_timeout_mayor_que_el_de_identity():
    """
    GIVEN que POST /orders puede esperar la llamada de Ticketing a Payments (hasta 6 s)
    WHEN se crea el proxy por defecto
    THEN el timeout hacia ticketing es de 10 s, mayor que el de identity (5 s), para no devolver 504 con la orden ya creada
    """
    proxy = HttpxUpstreamProxy()
    assert proxy.timeout_for("ticketing") == 10.0 and proxy.timeout_for("identity") == 5.0


@pytest.mark.asyncio
async def test_la_disponibilidad_es_publica_y_va_a_ticketing_sin_jwt():
    """
    GIVEN un visitante anónimo
    WHEN invoca GET /events/{event_id}/availability?include=seats
    THEN el Gateway lo reenvía a ticketing sin exigir JWT, con el mismo path y query
    """
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=200)
    event_id = str(uuid.uuid4())
    async with gateway_client(make_app(factory, proxy)) as client:
        resp = await client.get(f"/events/{event_id}/availability?include=seats", headers={"X-User-Id": "falso"})

    assert resp.status_code == 200
    call = proxy.calls[0]
    assert (call["upstream"], call["method"], call["path"], call["query"]) == (
        "ticketing", "GET", f"/events/{event_id}/availability", "include=seats")
    assert not [k for k in call["headers"] if k.lower().startswith("x-user-")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "upstream"),
    [("", "catalog"), ("/sections", "catalog"), ("/sections/" + str(uuid.uuid4()) + "/seats", "catalog")],
)
async def test_las_rutas_de_catalog_con_el_mismo_prefijo_siguen_en_catalog(path, upstream):
    """
    GIVEN el prefijo /events/{event_id} que comparten Catalog y la disponibilidad de Ticketing
    WHEN un visitante pide el detalle, las secciones o los asientos del evento
    THEN el Gateway las reenvía a catalog, no a ticketing
    """
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=200)
    event_id = str(uuid.uuid4())
    async with gateway_client(make_app(factory, proxy)) as client:
        await client.get(f"/events/{event_id}{path}")

    assert [c["upstream"] for c in proxy.calls] == [upstream]


@pytest.mark.asyncio
async def test_el_listado_de_ordenes_solo_llega_a_ticketing_con_rol_client():
    """
    GIVEN GET /orders
    WHEN lo invoca un event_owner y luego un client
    THEN el primero recibe 403 sin contactar a Ticketing; el segundo se reenvía con su Authorization y sin X-User-*
    """
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=200)
    async with gateway_client(make_app(factory, proxy)) as client:
        owner = await client.get("/orders", headers={"Authorization": f"Bearer {factory.mint(role='event_owner')}"})
        assert owner.status_code == 403 and proxy.calls == []
        token = factory.mint(role="client")
        ok = await client.get("/orders?page=2&status=PAID",
                              headers={"Authorization": f"Bearer {token}", "X-User-Role": "admin"})

    assert ok.status_code == 200
    call = proxy.calls[0]
    assert (call["upstream"], call["path"], call["query"]) == ("ticketing", "/orders", "page=2&status=PAID")
    sent = {k.lower(): v for k, v in call["headers"].items()}
    assert sent["authorization"] == f"Bearer {token}" and not [k for k in sent if k.startswith("x-user-")]

"""Tarea 11.1: ruteo del Gateway hacia Ticketing (D2): identidad reescrita desde el token, headers internos y errores."""

import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.domain.errors import UpstreamTimeout, UpstreamUnavailable

USER = str(uuid.uuid4())
ID = str(uuid.uuid4())


class FakeUpstream:
    """Ticketing simulado: guarda lo que recibe y responde con lo guionado."""

    def __init__(self, status=201, body=None, headers=None, error=None):
        self.requests, self._status, self._body, self._headers, self._error = [], status, body or {"ok": True}, headers or {}, error

    async def forward(self, request):
        from app.application.ports import UpstreamResponse

        self.requests.append(request)
        if self._error:
            raise self._error
        return UpstreamResponse(self._status, {"content-type": "application/json", **self._headers}, json.dumps(self._body).encode())


def make_app(upstream, role="CUSTOMER", user=USER):
    from app.domain.models import Identity, Role
    from app.infrastructure.adapters.fake_authenticator import FakeAuthenticator
    from main import create_app

    return create_app(authenticator=FakeAuthenticator(Identity(user, Role(role))), upstream=upstream)


async def call(app, method="POST", path="/holds", **kwargs):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gateway") as client:
        return await client.request(method, path, **kwargs)


def sent(upstream):
    return upstream.requests[0]


@pytest.mark.asyncio
async def test_sin_token_responde_401_sin_llamar_a_ticketing():
    """
    GIVEN el Gateway con la autenticación por defecto (fail closed: no hay validación de JWT todavía)
    WHEN llega POST /holds
    THEN responde 401 UNAUTHENTICATED con el envelope {code, message, request_id} y no llama a Ticketing
    """
    from main import create_app

    upstream = FakeUpstream()
    resp = await call(create_app(upstream=upstream), json={"event_id": "x"}, headers={"Authorization": "Bearer algo"})
    body = resp.json()
    assert resp.status_code == 401 and body["code"] == "UNAUTHENTICATED" and body["request_id"] == resp.headers["x-request-id"]
    assert upstream.requests == []


@pytest.mark.asyncio
async def test_la_identidad_sale_del_token_y_los_headers_del_cliente_se_descartan():
    """
    GIVEN un cliente que intenta falsificar X-User-Id y X-User-Role (en cualquier capitalización, y repetidos)
    WHEN el Gateway reenvía la solicitud a Ticketing
    THEN Ticketing recibe SOLO la identidad del token, y el Authorization del cliente no se reenvía
    """
    upstream = FakeUpstream()
    headers = [("x-user-id", "falso"), ("X-User-Id", "otro-falso"), ("X-USER-ROLE", "ADMIN"), ("Authorization", "Bearer t")]
    resp = await call(make_app(upstream), json={"a": 1}, headers=headers)
    assert resp.status_code == 201
    forwarded = {k.lower(): v for k, v in sent(upstream).headers.items()}
    assert (forwarded["x-user-id"], forwarded["x-user-role"]) == (USER, "CUSTOMER")
    assert "authorization" not in forwarded
    assert sum(1 for k in sent(upstream).headers if k.lower() == "x-user-id") == 1  # ningún duplicado del cliente


@pytest.mark.asyncio
async def test_propaga_el_x_request_id_del_cliente_o_genera_uno_y_lo_devuelve():
    """
    GIVEN una solicitud con X-Request-ID y otra sin él
    WHEN pasan por el Gateway
    THEN Ticketing recibe el mismo identificador que el cliente recibe en la respuesta (el del cliente, o uno generado)
    """
    upstream = FakeUpstream()
    app = make_app(upstream)
    first = await call(app, json={}, headers={"X-Request-ID": "req-123"})
    second = await call(app, json={})
    assert first.headers["x-request-id"] == "req-123" and sent(upstream).headers["X-Request-ID"] == "req-123"
    assert uuid.UUID(second.headers["x-request-id"]) and upstream.requests[1].headers["X-Request-ID"] == second.headers["x-request-id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [("POST", "/holds", "/holds"), ("DELETE", f"/holds/{ID}", f"/holds/{ID}"), ("POST", "/orders", "/orders"),
     ("GET", f"/orders/{ID}?x=1&y=dos", f"/orders/{ID}?x=1&y=dos")],
)
async def test_rutea_holds_y_orders_con_metodo_ruta_y_query(method, path, expected):
    """GIVEN las rutas de compra WHEN se llaman por el Gateway THEN Ticketing recibe el mismo método, ruta y query"""
    upstream = FakeUpstream()
    await call(make_app(upstream), method, path, headers={"If-Match": "2"})
    assert (sent(upstream).method, sent(upstream).path) == (method, expected)


@pytest.mark.asyncio
async def test_reenvia_el_cuerpo_y_solo_los_headers_permitidos():
    """
    GIVEN una solicitud con Idempotency-Key, If-Match, Content-Type, un header propio y una cookie
    WHEN se reenvía
    THEN el cuerpo llega idéntico y de los headers del cliente solo pasan los permitidos
    """
    upstream = FakeUpstream()
    payload = b'{"hold_id":"3f2a"}'
    key = str(uuid.uuid4())
    await call(make_app(upstream), "POST", "/orders", content=payload,
               headers={"Idempotency-Key": key, "If-Match": "1", "Content-Type": "application/json", "X-Otro": "x", "Cookie": "s=1"})
    request = sent(upstream)
    names = {k.lower() for k in request.headers}
    assert request.body == payload
    assert request.headers["Idempotency-Key"] == key and request.headers["If-Match"] == "1"
    assert names == {"idempotency-key", "if-match", "content-type", "x-user-id", "x-user-role", "x-request-id"}


@pytest.mark.asyncio
async def test_devuelve_la_respuesta_de_ticketing_sin_alterarla():
    """
    GIVEN un 503 de Ticketing con cuerpo de error, Retry-After y un header de replay
    WHEN se devuelve al cliente
    THEN llegan el mismo estado, cuerpo y los headers relevantes (Retry-After, Idempotent-Replay)
    """
    body = {"code": "PAYMENTS_UNAVAILABLE", "message": "m", "request_id": "r"}
    upstream = FakeUpstream(503, body, {"retry-after": "7", "idempotent-replay": "true", "x-interno": "no"})
    resp = await call(make_app(upstream), "POST", "/orders", json={})
    assert (resp.status_code, resp.json()) == (503, body)
    assert resp.headers["retry-after"] == "7" and resp.headers["idempotent-replay"] == "true" and "x-interno" not in resp.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ADMIN", "EVENT_OWNER"])
async def test_solo_los_clientes_compran_rbac_en_el_borde(role):
    """GIVEN un usuario con rol {role} WHEN intenta una ruta de compra THEN 403 FORBIDDEN y Ticketing ni se entera (ADR 010)"""
    upstream = FakeUpstream()
    resp = await call(make_app(upstream, role=role), json={})
    assert resp.status_code == 403 and resp.json()["code"] == "FORBIDDEN" and upstream.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "status", "code"), [
    (UpstreamUnavailable(), 503, "UPSTREAM_UNAVAILABLE"),
    (UpstreamTimeout(), 504, "UPSTREAM_TIMEOUT"),
])
async def test_si_ticketing_no_responde_el_gateway_falla_cerrado_con_envelope(error, status, code):
    """GIVEN Ticketing caído o lento WHEN llega una compra THEN 503 UPSTREAM_UNAVAILABLE o 504 UPSTREAM_TIMEOUT con el envelope"""
    resp = await call(make_app(FakeUpstream(error=error)), json={})
    assert resp.status_code == status and resp.json()["code"] == code and resp.json()["request_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/payments", "/webhooks/gateway", "/holdsX", "/orders/../payments", "/holds/no-es-uuid"])
async def test_las_rutas_internas_no_se_exponen(path):
    """GIVEN rutas de Payments o inexistentes WHEN se piden por el Gateway THEN 404 y no se llama a ningún servicio"""
    upstream = FakeUpstream()
    resp = await call(make_app(upstream), "POST", path, json={})
    assert resp.status_code == 404 and upstream.requests == []


@pytest.mark.asyncio
async def test_health_sigue_funcionando_sin_token():
    """GIVEN el Gateway WHEN se consulta /health sin Authorization THEN no exige autenticación (la sonda de Compose)"""
    from app.infrastructure.api.routes import health  # noqa: F401  (la ruta existe)

    resp = await call(make_app(FakeUpstream()), "GET", "/health")
    assert resp.status_code in (200, 503) and "components" in resp.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "expected"), [
    (httpx.ConnectError("caído"), UpstreamUnavailable),
    (httpx.ReadTimeout("lento"), UpstreamTimeout),
])
async def test_http_upstream_traduce_los_errores_de_red_a_errores_de_dominio(error, expected):
    """GIVEN un transporte que falla con ConnectError o ReadTimeout WHEN HttpUpstream reenvía THEN lanza UpstreamUnavailable o UpstreamTimeout"""
    from app.application.ports import UpstreamRequest
    from app.infrastructure.adapters.http_upstream import HttpUpstream

    def boom(request):
        raise error

    upstream = HttpUpstream("http://ticketing:8000", transport=httpx.MockTransport(boom))
    with pytest.raises(expected):
        await upstream.forward(UpstreamRequest("POST", "/holds", {}, b"{}"))
    await upstream.aclose()


@pytest.mark.asyncio
async def test_http_upstream_devuelve_estado_headers_y_cuerpo_de_ticketing():
    """GIVEN un Ticketing que responde 202 con cuerpo WHEN HttpUpstream reenvía THEN devuelve ese estado, headers y cuerpo y envía lo pedido"""
    from app.application.ports import UpstreamRequest
    from app.infrastructure.adapters.http_upstream import HttpUpstream

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(202, json={"ok": 1}, headers={"Retry-After": "3"})

    upstream = HttpUpstream("http://ticketing:8000", transport=httpx.MockTransport(handler))
    response = await upstream.forward(UpstreamRequest("POST", "/orders?a=1", {"X-User-Id": "u"}, b'{"h":1}'))
    assert (response.status, response.headers["retry-after"], json.loads(response.body)) == (202, "3", {"ok": 1})
    assert (str(seen[0].url), seen[0].headers["x-user-id"], seen[0].content) == ("http://ticketing:8000/orders?a=1", "u", b'{"h":1}')
    await upstream.aclose()

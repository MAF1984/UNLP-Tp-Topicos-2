"""El Gateway reenvía sin cambios la cabecera de diagnóstico `X-Cache` de los servicios (change 07-cache-multicapa)."""

import uuid

import httpx
import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory


class CachedProxy(UpstreamProxyPort):
    def __init__(self, x_cache: str):
        self._x_cache = x_cache

    async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
        return ProxyResponse(
            status_code=200, content=b"{}", headers={"content-type": "application/json", "X-Cache": self._x_cache}
        )


def make_app(proxy):
    factory = TestJWTFactory()

    async def fetch_jwks() -> dict:
        return factory.jwks()

    verifier = JWKSVerifier(jwks_fetcher=fetch_jwks, issuer="ticketera-identity", audience="ticketera-api")
    return create_gateway_app(token_verifier=verifier, proxy=proxy)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["HIT", "MISS", "STALE", "BYPASS"])
@pytest.mark.parametrize("path", ["/events", f"/events/{uuid.uuid4()}", f"/events/{uuid.uuid4()}/sections/{uuid.uuid4()}/seats",
                                  f"/events/{uuid.uuid4()}/availability"])
async def test_una_respuesta_con_x_cache_llega_al_cliente_sin_cambios(path, value):
    async with AsyncClient(transport=ASGITransport(app=make_app(CachedProxy(value))), base_url="http://gw") as client:
        resp = await client.get(path)

    assert resp.status_code == 200 and resp.headers["x-cache"] == value


@pytest.mark.asyncio
async def test_el_proxy_httpx_conserva_la_cabecera_x_cache_del_upstream():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, headers={"X-Cache": "HIT", "Connection": "close"})

    proxy = HttpxUpstreamProxy(transports={"catalog": httpx.MockTransport(handler)})

    response = await proxy.forward("catalog", "GET", "/events", "", {}, b"")

    headers = {k.lower(): v for k, v in response.headers.items()}
    assert headers["x-cache"] == "HIT"
    assert "connection" not in headers  # las hop-by-hop siguen filtrándose

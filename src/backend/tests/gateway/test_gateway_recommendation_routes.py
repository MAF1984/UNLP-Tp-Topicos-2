"""Tests de rutas de Recommendation en el API Gateway (change 08-recommendations-service)."""

import uuid

import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.infrastructure.route_table import ROUTE_TABLE
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory


class RecordingProxy(UpstreamProxyPort):
    def __init__(self, status_code: int = 200):
        self.calls: list[dict] = []
        self._status_code = status_code

    async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
        self.calls.append(
            {"upstream": upstream, "method": method, "path": path, "query": query, "headers": headers, "body": body}
        )
        return ProxyResponse(
            status_code=self._status_code,
            content=b'{"items":[],"personalized":false,"degraded":false,"strategy":"popularity"}',
            headers={"content-type": "application/json"},
        )


def _make_app(factory: TestJWTFactory, proxy: UpstreamProxyPort):
    async def fetch_jwks() -> dict:
        return factory.jwks()

    verifier = JWKSVerifier(jwks_fetcher=fetch_jwks, issuer="ticketera-identity", audience="ticketera-api")
    return create_gateway_app(token_verifier=verifier, proxy=proxy)


def test_route_table_and_timeout_for_recommendation() -> None:
    rows = {(p.method, p.template): p for p in ROUTE_TABLE if p.upstream == "recommendation"}
    assert set(rows) == {
        ("GET", "/recommendations"),
        ("GET", "/recommendations/preferences"),
        ("PATCH", "/recommendations/preferences"),
        ("DELETE", "/recommendations/preferences/history"),
    }
    assert rows[("GET", "/recommendations")].public is True
    assert rows[("GET", "/recommendations/preferences")].public is False
    assert rows[("PATCH", "/recommendations/preferences")].public is False
    assert rows[("DELETE", "/recommendations/preferences/history")].public is False

    proxy = HttpxUpstreamProxy()
    assert proxy.timeout_for("recommendation") == pytest.approx(3.5)


@pytest.mark.asyncio
async def test_get_recommendations_is_public_and_forwards_optional_authorization() -> None:
    factory, proxy = TestJWTFactory(), RecordingProxy()
    token = factory.mint(sub=str(uuid.uuid4()), role="client")
    async with AsyncClient(transport=ASGITransport(app=_make_app(factory, proxy)), base_url="http://gw") as client:
        r_anon = await client.get("/recommendations?q=jazz&limit=3")
        assert r_anon.status_code == 200
        assert proxy.calls[0]["upstream"] == "recommendation"
        assert proxy.calls[0]["query"] == "q=jazz&limit=3"

        r_auth = await client.get("/recommendations?limit=5", headers={"Authorization": f"Bearer {token}"})
        assert r_auth.status_code == 200
        sent = {k.lower(): v for k, v in proxy.calls[1]["headers"].items()}
        assert sent["authorization"] == f"Bearer {token}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/recommendations/preferences"),
        ("PATCH", "/recommendations/preferences"),
        ("DELETE", "/recommendations/preferences/history"),
    ],
)
async def test_preferences_routes_require_auth(method: str, path: str) -> None:
    factory, proxy = TestJWTFactory(), RecordingProxy()
    token = factory.mint(sub=str(uuid.uuid4()), role="client")
    async with AsyncClient(transport=ASGITransport(app=_make_app(factory, proxy)), base_url="http://gw") as client:
        r_unauth = await client.request(method, path)
        assert r_unauth.status_code == 401
        assert proxy.calls == []

        r_auth = await client.request(method, path, headers={"Authorization": f"Bearer {token}"})
        assert r_auth.status_code == 200
        assert proxy.calls[0]["upstream"] == "recommendation"

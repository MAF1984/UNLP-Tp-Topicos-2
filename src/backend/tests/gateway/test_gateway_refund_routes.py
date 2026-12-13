"""Rutas de devoluciones (/refunds) en el API Gateway (11-refunds-saga, ADR 008 rev. 2)."""

import uuid

import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory

REFUND_ID = str(uuid.uuid4())
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


class RecordingProxy(UpstreamProxyPort):
    def __init__(self, status_code: int = 200):
        self.calls: list[dict] = []
        self._status_code = status_code

    async def forward(self, upstream, method, path, query, headers, body) -> ProxyResponse:
        self.calls.append(
            {"upstream": upstream, "method": method, "path": path, "query": query, "headers": headers, "body": body}
        )
        return ProxyResponse(status_code=self._status_code, content=b'{"ok":true}', headers={"content-type": "application/json"})


def _app(factory: TestJWTFactory, proxy: UpstreamProxyPort):
    async def fetch_jwks() -> dict:
        return factory.jwks()

    verifier = JWKSVerifier(jwks_fetcher=fetch_jwks, issuer="ticketera-identity", audience="ticketera-api")
    return create_gateway_app(token_verifier=verifier, proxy=proxy)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "allowed", "forbidden"),
    [
        ("POST", "/refunds", ("client",), ("admin", "event_owner")),
        ("GET", "/refunds", ("client", "admin"), ("event_owner",)),
        ("GET", f"/refunds/{REFUND_ID}", ("client", "admin"), ("event_owner",)),
        ("POST", f"/refunds/{REFUND_ID}/approve", ("admin",), ("client", "event_owner")),
        ("POST", f"/refunds/{REFUND_ID}/reject", ("admin",), ("client", "event_owner")),
    ],
)
async def test_gateway_aplica_rbac_y_reenvia_headers_en_rutas_de_refunds(method, path, allowed, forbidden):
    factory, proxy = TestJWTFactory(), RecordingProxy(status_code=200)
    async with AsyncClient(transport=ASGITransport(app=_app(factory, proxy)), base_url="http://gw") as client:
        # Sin token -> 401
        anon = await client.request(method, path)
        assert anon.status_code == 401
        assert proxy.calls == []

        # Roles no permitidos -> 403 sin llamar a Ticketing
        for role in forbidden:
            resp = await client.request(method, path, headers={"Authorization": f"Bearer {factory.mint(role=role)}"})
            assert resp.status_code == 403 and resp.json()["error"]["code"] == "FORBIDDEN_ROLE"
        assert proxy.calls == []

        # Roles permitidos -> reenvía a ticketing con Authorization, Idempotency-Key y traceparent, sin X-User-*
        for role in allowed:
            proxy.calls.clear()
            token = factory.mint(role=role)
            idem = str(uuid.uuid4())
            ok = await client.request(
                method,
                f"{path}?status=REQUESTED&page=1",
                content=b'{"reason":"test"}',
                headers={
                    "Authorization": f"Bearer {token}",
                    "Idempotency-Key": idem,
                    "traceparent": TRACEPARENT,
                    "X-User-Role": "admin",
                    "Content-Type": "application/json",
                },
            )
            assert ok.status_code == 200
            assert len(proxy.calls) == 1
            call = proxy.calls[0]
            assert (call["upstream"], call["method"], call["path"], call["query"]) == (
                "ticketing",
                method,
                path,
                "status=REQUESTED&page=1",
            )
            sent = {k.lower(): v for k, v in call["headers"].items()}
            assert sent["authorization"] == f"Bearer {token}"
            assert sent["idempotency-key"] == idem
            assert sent["traceparent"] == TRACEPARENT
            assert not [k for k in sent if k.startswith("x-user-")]

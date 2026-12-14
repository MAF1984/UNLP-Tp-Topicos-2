import httpx
import pytest
from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory


class RecordingProxy(UpstreamProxyPort):
    def __init__(self, status_code: int = 200, body: bytes = b'{"ok":true}', error: Exception | None = None):
        self.calls: list[dict] = []
        self._status_code = status_code
        self._body = body
        self._error = error

    async def forward(
        self,
        upstream: str,
        method: str,
        path: str,
        query: str,
        headers: dict[str, str],
        body: bytes,
    ) -> ProxyResponse:
        self.calls.append(
            {
                "upstream": upstream,
                "method": method,
                "path": path,
                "query": query,
                "headers": headers,
                "body": body,
            }
        )
        if self._error is not None:
            raise self._error
        return ProxyResponse(
            status_code=self._status_code,
            content=self._body,
            headers={"content-type": "application/json"},
        )


def _make_verifier(factory: TestJWTFactory, fetch_counter: list[int] | None = None, fail_fetch: bool = False):
    async def _fetcher() -> dict:
        if fetch_counter is not None:
            fetch_counter.append(1)
        if fail_fetch:
            raise httpx.ConnectError("Identity down")
        return factory.jwks()

    return JWKSVerifier(jwks_fetcher=_fetcher, issuer="ticketera-identity", audience="ticketera-api")


@pytest.mark.asyncio
async def test_route_matching_404_405_before_auth_and_public_routes():
    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        # Ruta inexistente sin token -> 404 (NO 401)
        r404 = await client.get("/no-existe")
        assert r404.status_code == 404
        assert r404.json()["error"]["code"] == "ROUTE_NOT_FOUND"
        assert len(proxy.calls) == 0

        # Método no permitido sin token -> 405
        r405 = await client.delete("/auth/login")
        assert r405.status_code == 405
        assert r405.json()["error"]["code"] == "METHOD_NOT_ALLOWED"

        # Ruta pública con Authorization inválido -> se ignora y pasa
        r_pub = await client.post(
            "/auth/login",
            json={"email": "a@b.com", "password": "x"},
            headers={"Authorization": "Bearer totally-broken-token"},
        )
        assert r_pub.status_code == 200
        assert len(proxy.calls) == 1


@pytest.mark.asyncio
async def test_jwt_validation_algorithms_claims_and_jwks_resilience():
    factory = TestJWTFactory(kid="k-1")
    fetches: list[int] = []
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory, fetches), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        # Sin token -> 401 + WWW-Authenticate
        r_no = await client.get("/admin/ping")
        assert r_no.status_code == 401
        assert r_no.headers.get("www-authenticate") == "Bearer"
        assert r_no.json()["error"]["code"] == "UNAUTHENTICATED"

        # alg=none y HS256 rechazados
        for bad_tok in [
            factory.mint(role="admin", alg="none"),
            factory.mint(role="admin", alg="HS256"),
            factory.mint(role="admin", exp_offset=-120),
            factory.mint(role="admin", aud="wrong-aud"),
            factory.mint(role="admin", iss="wrong-iss"),
        ]:
            r_bad = await client.get("/admin/ping", headers={"Authorization": f"Bearer {bad_tok}"})
            assert r_bad.status_code == 401

        # Token válido con leeway de 20s (< 30s) pasa
        leeway_tok = factory.mint(role="admin", exp_offset=-20)
        r_ok = await client.get("/admin/ping", headers={"Authorization": f"Bearer {leeway_tok}"})
        assert r_ok.status_code == 200
        assert r_ok.json() == {"status": "ok", "role": "admin"}
        assert len(fetches) == 1

        # Segunda llamada usa caché sin re-consultar JWKS
        r_ok2 = await client.get("/admin/ping", headers={"Authorization": f"Bearer {leeway_tok}"})
        assert r_ok2.status_code == 200
        assert len(fetches) == 1

        # kid desconocido repetido respeta cooldown (a lo sumo 1 refetch extra)
        unknown_kid_tok = factory.mint(role="admin", kid="unknown-999")
        for _ in range(5):
            r_unk = await client.get("/admin/ping", headers={"Authorization": f"Bearer {unknown_kid_tok}"})
            assert r_unk.status_code == 401
        assert len(fetches) <= 2


@pytest.mark.asyncio
async def test_jwks_cold_cache_identity_down_returns_503_while_public_works():
    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory, fail_fetch=True), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        tok = factory.mint(role="admin")
        r503 = await client.get("/admin/ping", headers={"Authorization": f"Bearer {tok}"})
        assert r503.status_code == 503
        assert r503.json()["error"]["code"] == "AUTH_UNAVAILABLE"

        # Ruta pública sigue operando
        r_pub = await client.post("/auth/login", json={"email": "a@b.com", "password": "x"})
        assert r_pub.status_code == 200


@pytest.mark.asyncio
async def test_rbac_forbidden_and_proxy_strips_spoofed_headers_and_limits_body():
    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        # client intentando ruta admin -> 403
        client_tok = factory.mint(role="client")
        r403 = await client.patch(
            "/admin/users/00000000-0000-0000-0000-000000000001/role",
            json={"role": "admin"},
            headers={"Authorization": f"Bearer {client_tok}"},
        )
        assert r403.status_code == 403
        assert r403.json()["error"]["code"] == "FORBIDDEN_ROLE"
        assert len(proxy.calls) == 0

        # Proxy elimina X-User-* y hop-by-hop
        r_login = await client.post(
            "/auth/login",
            json={"email": "a@b.com", "password": "x"},
            headers={
                "X-User-Id": "spoofed",
                "X-User-Role": "admin",
                "Connection": "keep-alive",
                "X-Request-ID": "req-clean-1",
            },
        )
        assert r_login.status_code == 200
        sent_headers = {k.lower(): v for k, v in proxy.calls[-1]["headers"].items()}
        assert "x-user-id" not in sent_headers
        assert "x-user-role" not in sent_headers
        assert "connection" not in sent_headers
        assert sent_headers["x-request-id"] == "req-clean-1"
        assert "traceparent" in sent_headers

        # Body > 1 MiB -> 413
        big_payload = b"x" * (1024 * 1024 + 10)
        r413 = await client.post("/auth/login", content=big_payload)
        assert r413.status_code == 413
        assert r413.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_proxy_upstream_errors_return_503_and_504():
    factory = TestJWTFactory()

    app_503 = create_gateway_app(
        token_verifier=_make_verifier(factory),
        proxy=RecordingProxy(error=httpx.ConnectError("refused")),
    )
    async with AsyncClient(transport=ASGITransport(app=app_503), base_url="http://gw") as client:
        r = await client.post("/auth/login", json={})
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"

    app_504 = create_gateway_app(
        token_verifier=_make_verifier(factory),
        proxy=RecordingProxy(error=httpx.ReadTimeout("timed out")),
    )
    async with AsyncClient(transport=ASGITransport(app=app_504), base_url="http://gw") as client:
        r = await client.post("/auth/login", json={})
        assert r.status_code == 504
        assert r.json()["error"]["code"] == "UPSTREAM_TIMEOUT"


@pytest.mark.asyncio
async def test_gateway_catalog_routes_precedence_rbac_and_normalized_path():
    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        # Rutas públicas de catálogo (incluso con slash final normalizado)
        r_list = await client.get("/events/")
        assert r_list.status_code == 200
        assert proxy.calls[-1]["upstream"] == "catalog"
        assert proxy.calls[-1]["path"] == "/events"

        ev_id = "00000000-0000-0000-0000-000000000010"
        sec_id = "00000000-0000-0000-0000-000000000020"
        for pub_path in [
            f"/events/{ev_id}",
            f"/events/{ev_id}/sections",
            f"/events/{ev_id}/sections/{sec_id}/seats",
        ]:
            r = await client.get(pub_path)
            assert r.status_code == 200
            assert proxy.calls[-1]["upstream"] == "catalog"

        # Precedencia: GET /events/mine requiere autenticación (NO hace match como /{event_id})
        r_mine_anon = await client.get("/events/mine")
        assert r_mine_anon.status_code == 401

        # Client rechazado en POST /events y DELETE /events/{id}/sections/{sid}
        client_tok = factory.mint(role="client")
        r_cli_post = await client.post(
            "/events",
            json={},
            headers={"Authorization": f"Bearer {client_tok}"},
        )
        assert r_cli_post.status_code == 403
        assert r_cli_post.json()["error"]["code"] == "FORBIDDEN_ROLE"

        r_cli_del = await client.delete(
            f"/events/{ev_id}/sections/{sec_id}",
            headers={"Authorization": f"Bearer {client_tok}"},
        )
        assert r_cli_del.status_code == 403

        # Método no permitido: DELETE /events/{id} -> 405
        r_del_ev = await client.delete(f"/events/{ev_id}")
        assert r_del_ev.status_code == 405

        # Event owner autorizado + sanitización de X-User-*
        owner_tok = factory.mint(role="event_owner")
        r_owner_mine = await client.get(
            "/events/mine",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_owner_mine.status_code == 200
        assert proxy.calls[-1]["upstream"] == "catalog"

        r_owner_post = await client.post(
            "/events/",
            json={"title": "Test"},
            headers={
                "Authorization": f"Bearer {owner_tok}",
                "X-User-Id": "spoofed",
                "X-User-Role": "admin",
            },
        )
        assert r_owner_post.status_code == 200
        assert proxy.calls[-1]["path"] == "/events"
        sent = {k.lower(): v for k, v in proxy.calls[-1]["headers"].items()}
        assert "x-user-id" not in sent
        assert "x-user-role" not in sent

        r_owner_del_sec = await client.delete(
            f"/events/{ev_id}/sections/{sec_id}",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_owner_del_sec.status_code == 200
        assert proxy.calls[-1]["upstream"] == "catalog"


@pytest.mark.asyncio
async def test_gateway_admin_list_users_rbac_and_query_propagation():
    factory = TestJWTFactory()
    proxy = RecordingProxy(body=b'{"items":[],"total":0,"page":1,"page_size":20}')
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        assert (await client.get("/admin/users")).status_code == 401
        for role in ("client", "event_owner"):
            tok = factory.mint(role=role)
            r = await client.get("/admin/users", headers={"Authorization": f"Bearer {tok}"})
            assert r.status_code == 403
            assert r.json()["error"]["code"] == "FORBIDDEN_ROLE"
        assert len(proxy.calls) == 0

        admin_tok = factory.mint(role="admin")
        r_ok = await client.get(
            "/admin/users?q=demo&role=client&page=2",
            headers={"Authorization": f"Bearer {admin_tok}", "X-User-Role": "spoofed"},
        )
        assert r_ok.status_code == 200
        assert proxy.calls[-1]["upstream"] == "identity"
        assert proxy.calls[-1]["path"] == "/admin/users"
        assert proxy.calls[-1]["query"] == "q=demo&role=client&page=2"
        assert "x-user-role" not in {k.lower() for k in proxy.calls[-1]["headers"]}


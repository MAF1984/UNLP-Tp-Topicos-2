import httpx
import pytest
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from identity.test_identity_api import _build_test_identity_app
from identity_app.application.bootstrap import bootstrap_initial_admin


@pytest.mark.asyncio
async def test_e2e_gateway_to_identity_full_lifecycle():
    """
    Flujo E2E completo en proceso (Gateway -> HttpxUpstreamProxy -> ASGITransport -> Identity):
    bootstrap admin -> register -> login -> /auth/me -> refresh -> admin cambia rol -> 403 de client -> X-Request-ID.
    """
    identity_app, user_repo, _, audit_log, hasher, _ = _build_test_identity_app()
    created_admin = await bootstrap_initial_admin(
        user_repo=user_repo,
        hasher=hasher,
        email="admin@ticketera.local",
        password="AdminSecret123!",
    )
    assert created_admin is True

    identity_transport = ASGITransport(app=identity_app)

    async def _fetch_jwks_from_identity() -> dict:
        async with httpx.AsyncClient(transport=identity_transport, base_url="http://identity") as c:
            r = await c.get("/.well-known/jwks.json")
            r.raise_for_status()
            return r.json()

    gateway_app = create_gateway_app(
        token_verifier=JWKSVerifier(jwks_fetcher=_fetch_jwks_from_identity),
        proxy=HttpxUpstreamProxy(
            upstreams={"identity": "http://identity"},
            transports={"identity": identity_transport},
        ),
    )

    async with AsyncClient(transport=ASGITransport(app=gateway_app), base_url="http://gateway") as client:
        # 1. Registro de cliente a través del Gateway
        r_reg = await client.post(
            "/auth/register",
            json={"email": "lucia@example.com", "password": "LuciaPassword123!", "role": "client"},
            headers={"X-Request-ID": "e2e-req-1"},
        )
        assert r_reg.status_code == 201
        assert r_reg.headers["X-Request-ID"] == "e2e-req-1"
        lucia_id = r_reg.json()["id"]

        # 2. Login de cliente
        r_login = await client.post(
            "/auth/login",
            json={"email": "lucia@example.com", "password": "LuciaPassword123!"},
        )
        assert r_login.status_code == 200
        lucia_tokens = r_login.json()

        # 3. GET /auth/me validado en Gateway (JWKS real de Identity) + proxy a Identity
        r_me = await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {lucia_tokens['access_token']}", "X-Request-ID": "e2e-me-1"},
        )
        assert r_me.status_code == 200
        assert r_me.json()["email"] == "lucia@example.com"
        assert r_me.headers["X-Request-ID"] == "e2e-me-1"

        # 4. Cliente intenta cambiar su propio rol -> 403 en Gateway
        r_forb = await client.patch(
            f"/admin/users/{lucia_id}/role",
            json={"role": "admin"},
            headers={"Authorization": f"Bearer {lucia_tokens['access_token']}"},
        )
        assert r_forb.status_code == 403
        assert r_forb.json()["error"]["code"] == "FORBIDDEN_ROLE"

        # 5. Login del admin bootstrappeado y promoción de Lucía a event_owner
        r_adm_login = await client.post(
            "/auth/login",
            json={"email": "admin@ticketera.local", "password": "AdminSecret123!"},
        )
        assert r_adm_login.status_code == 200
        admin_access = r_adm_login.json()["access_token"]

        r_promote = await client.patch(
            f"/admin/users/{lucia_id}/role",
            json={"role": "event_owner"},
            headers={"Authorization": f"Bearer {admin_access}", "X-Request-ID": "e2e-promote-1"},
        )
        assert r_promote.status_code == 200
        assert r_promote.json()["role"] == "event_owner"
        assert len(audit_log.entries) == 1

        # 6. Refresh de Lucía emite nuevo JWT con el rol actualizado (event_owner)
        r_ref = await client.post(
            "/auth/refresh",
            json={"refresh_token": lucia_tokens["refresh_token"]},
        )
        assert r_ref.status_code == 200
        new_me = await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {r_ref.json()['access_token']}"},
        )
        assert new_me.status_code == 200
        assert new_me.json()["role"] == "event_owner"

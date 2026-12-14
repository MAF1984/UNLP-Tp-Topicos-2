from pathlib import Path
from uuid import uuid4

import jwt
import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from identity.test_identity_domain_unit import (
    FakeAuditLog,
    FakeRefreshRepo,
    FakeUserRepo,
)
from identity_app.application.admin_service import AdminService
from identity_app.application.auth_service import AuthService, LoginLockConfig
from identity_app.domain.entities import Role, User
from identity_app.infrastructure.api import dependencies as deps
from identity_app.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager
from identity_app.main import create_app
from shared.jwt_factory import TestJWTFactory


def _build_test_identity_app(key_manager: JWTKeyManager | None = None):
    km = key_manager or JWTKeyManager(
        private_key_pem=TestJWTFactory(kid="k-primary").private_key_pem,
        kid="k-primary",
    )
    user_repo = FakeUserRepo()
    refresh_repo = FakeRefreshRepo()
    audit_log = FakeAuditLog()
    hasher = Argon2PasswordHasher()
    auth_service = AuthService(
        user_repo=user_repo,
        refresh_repo=refresh_repo,
        hasher=hasher,
        token_issuer=km,
        lock_config=LoginLockConfig(max_attempts=5, base_seconds=60, max_seconds=900),
    )
    admin_service = AdminService(user_repo=user_repo, refresh_repo=refresh_repo, audit_log=audit_log)

    app = create_app(key_manager=km, enable_lifespan=False)
    app.dependency_overrides[deps.get_auth_service] = lambda: auth_service
    app.dependency_overrides[deps.get_admin_service] = lambda: admin_service
    app.dependency_overrides[deps.get_key_manager] = lambda: km
    return app, user_repo, refresh_repo, audit_log, hasher, km


def test_key_manager_fails_fast_without_private_key():
    with pytest.raises(RuntimeError):
        JWTKeyManager(private_key_pem="", kid="k1", allow_ephemeral=False)


@pytest.mark.asyncio
async def test_jwks_and_key_rotation():
    old_factory = TestJWTFactory(kid="k-old")
    new_factory = TestJWTFactory(kid="k-new")
    km = JWTKeyManager(
        private_key_pem=new_factory.private_key_pem,
        kid="k-new",
        previous_public_keys={"k-old": old_factory.public_key_pem},
    )
    app, *_ = _build_test_identity_app(key_manager=km)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://identity") as client:
        resp = await client.get("/.well-known/jwks.json")
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "public, max-age=600"
        kids = {k["kid"] for k in resp.json()["keys"]}
        assert kids == {"k-new", "k-old"}
        for k in resp.json()["keys"]:
            assert "d" not in k  # Sin material privado

    # Token firmado con clave anterior sigue siendo verificable
    old_token = old_factory.mint(sub=str(uuid4()), role="client")
    claims = km.verify_access_token(old_token)
    assert claims["role"] == "client"


@pytest.mark.asyncio
async def test_identity_full_auth_and_admin_flows():
    app, user_repo, _, audit_log, hasher, km = _build_test_identity_app()
    admin_id = uuid4()
    await user_repo.create(
        User(
            id=admin_id,
            email="admin@example.com",
            password_hash=await hasher.hash("AdminPass1234!"),
            role=Role.ADMIN,
        )
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://identity") as client:
        # 1. Registro exitoso
        r = await client.post(
            "/auth/register",
            json={"email": "Ana@Example.com", "password": "ClientPass1234!", "role": "client"},
            headers={"X-Request-ID": "req-reg-1"},
        )
        assert r.status_code == 201
        created = r.json()
        assert created["email"] == "ana@example.com"
        assert "password_hash" not in created

        # 2. Email duplicado -> 409 con error envelope
        r_dup = await client.post(
            "/auth/register",
            json={"email": "ana@example.com", "password": "ClientPass1234!", "role": "client"},
            headers={"X-Request-ID": "req-dup-1"},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"
        assert r_dup.json()["error"]["request_id"] == "req-dup-1"

        # 3. Autoasignación de admin -> 403
        r_adm = await client.post(
            "/auth/register",
            json={"email": "bad@example.com", "password": "ClientPass1234!", "role": "admin"},
        )
        assert r_adm.status_code == 403
        assert r_adm.json()["error"]["code"] == "FORBIDDEN_ROLE"

        # 4. Login exitoso y claims JWT ES256
        r_login = await client.post(
            "/auth/login",
            json={"email": "ana@example.com", "password": "ClientPass1234!"},
        )
        assert r_login.status_code == 200
        tokens = r_login.json()
        assert tokens["token_type"] == "bearer"
        assert tokens["expires_in"] == 900
        header = jwt.get_unverified_header(tokens["access_token"])
        assert header["alg"] == "ES256" and header["kid"] == "k-primary"

        # 5. /auth/me con token válido
        r_me = await client.get(
            "/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
        )
        assert r_me.status_code == 200
        assert r_me.json()["email"] == "ana@example.com"

        # 6. Defensa en profundidad: acceso directo sin token o con X-User-Role falsificado -> 401
        r_spoof = await client.patch(
            f"/admin/users/{created['id']}/role",
            json={"role": "event_owner"},
            headers={"X-User-Role": "admin", "X-User-Id": str(admin_id)},
        )
        assert r_spoof.status_code == 401
        assert r_spoof.json()["error"]["code"] == "UNAUTHENTICATED"

        # 7. Cliente intentando cambiar rol -> 403
        r_forb = await client.patch(
            f"/admin/users/{created['id']}/role",
            json={"role": "event_owner"},
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert r_forb.status_code == 403
        assert r_forb.json()["error"]["code"] == "FORBIDDEN_ROLE"

        # 8. Admin cambia rol -> 200 y audita
        admin_token, _ = km.issue_access_token(admin_id, Role.ADMIN)
        r_ok = await client.patch(
            f"/admin/users/{created['id']}/role",
            json={"role": "event_owner"},
            headers={"Authorization": f"Bearer {admin_token}", "X-Request-ID": "trace-role-1"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["role"] == "event_owner"
        assert len(audit_log.entries) == 1

        # 9. Bloqueo progresivo 429 + Retry-After
        for _ in range(5):
            r_bad = await client.post(
                "/auth/login",
                json={"email": "ana@example.com", "password": "WrongPassword999"},
            )
            assert r_bad.status_code == 401
        r_locked = await client.post(
            "/auth/login",
            json={"email": "ana@example.com", "password": "ClientPass1234!"},
        )
        assert r_locked.status_code == 429
        assert r_locked.json()["error"]["code"] == "ACCOUNT_LOCKED"
        assert int(r_locked.headers["retry-after"]) > 0

        # 10. Logout -> 204
        r_out = await client.post(
            "/auth/logout",
            json={"refresh_token": tokens["refresh_token"]},
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert r_out.status_code == 204


def test_identity_openapi_matches_contract():
    app, *_ = _build_test_identity_app()
    generated = app.openapi()
    contract_path = Path("docs/api/identity.openapi.yaml")
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))

    for path, methods in contract["paths"].items():
        assert path in generated["paths"], f"Falta la ruta {path} en app.openapi()"
        for method in methods:
            assert method in generated["paths"][path], f"Falta {method.upper()} {path}"


@pytest.mark.asyncio
async def test_admin_list_users_paginates_filters_and_protects_role():
    app, user_repo, _, _, hasher, km = _build_test_identity_app()
    admin_id = uuid4()
    client_id = uuid4()
    owner_id = uuid4()
    for uid, mail, role in [
        (admin_id, "admin@ticketera.local", Role.ADMIN),
        (client_id, "cliente.demo@ejemplo.com", Role.CLIENT),
        (owner_id, "owner.demo@ejemplo.com", Role.EVENT_OWNER),
    ]:
        await user_repo.create(User(id=uid, email=mail, password_hash=await hasher.hash("Pass123456!"), role=role))

    admin_token, _ = km.issue_access_token(admin_id, Role.ADMIN)
    client_token, _ = km.issue_access_token(client_id, Role.CLIENT)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://identity") as client:
        assert (await client.get("/admin/users")).status_code == 401
        r_forb = await client.get("/admin/users", headers={"Authorization": f"Bearer {client_token}"})
        assert r_forb.status_code == 403

        r_all = await client.get("/admin/users?page=1&page_size=2", headers={"Authorization": f"Bearer {admin_token}"})
        assert r_all.status_code == 200
        body = r_all.json()
        assert body["total"] == 3
        assert body["page"] == 1
        assert body["page_size"] == 2
        assert len(body["items"]) == 2
        assert all("password_hash" not in item for item in body["items"])

        r_q = await client.get(
            "/admin/users?q=DEMO&role=client", headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert r_q.status_code == 200
        q_body = r_q.json()
        assert q_body["total"] == 1
        assert q_body["items"][0]["email"] == "cliente.demo@ejemplo.com"

        r_ids = await client.get(
            f"/admin/users?ids={client_id},{owner_id}", headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert r_ids.status_code == 200
        assert {item["email"] for item in r_ids.json()["items"]} == {
            "cliente.demo@ejemplo.com",
            "owner.demo@ejemplo.com",
        }

        r_bad_ids = await client.get(
            "/admin/users?ids=no-es-uuid", headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert r_bad_ids.status_code == 422

        r_bad_role = await client.get(
            "/admin/users?role=superadmin", headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert r_bad_role.status_code == 422

        r_bad_size = await client.get(
            "/admin/users?page_size=51", headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert r_bad_size.status_code == 422

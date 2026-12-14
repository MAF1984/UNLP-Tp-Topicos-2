import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from identity_app.application.admin_service import AdminService
from identity_app.application.auth_service import AuthService, LoginLockConfig
from identity_app.application.bootstrap import bootstrap_initial_admin
from identity_app.application.ports import (
    AuditLogPort,
    PasswordHasherPort,
    RefreshTokenRepositoryPort,
    TokenIssuerPort,
    UserRepositoryPort,
)
from identity_app.domain.entities import AuditEntry, RefreshTokenRecord, Role, User
from identity_app.domain.exceptions import (
    AccountLockedError,
    EmailAlreadyExistsError,
    ForbiddenRoleError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    LastAdminProtectedError,
    RefreshTokenReusedError,
    UserNotFoundError,
    ValidationError,
)


class FakeUserRepo(UserRepositoryPort):
    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}

    async def get_by_id(self, user_id: UUID) -> User | None:
        return self.users.get(user_id)

    async def get_by_email(self, normalized_email: str) -> User | None:
        for u in self.users.values():
            if u.email == normalized_email:
                return u
        return None

    async def create(self, user: User) -> User:
        if await self.get_by_email(user.email):
            raise EmailAlreadyExistsError()
        self.users[user.id] = user
        return user

    async def update(self, user: User) -> User:
        self.users[user.id] = user
        return user

    async def count_active_admins(self) -> int:
        return sum(1 for u in self.users.values() if u.role == Role.ADMIN and u.is_active)

    async def list_users(
        self,
        *,
        q: str | None = None,
        role: Role | None = None,
        user_ids: list[UUID] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[User], int]:
        filtered = list(self.users.values())
        if q:
            needle = q.lower()
            filtered = [u for u in filtered if needle in u.email.lower()]
        if role is not None:
            filtered = [u for u in filtered if u.role == role]
        if user_ids is not None:
            allowed = set(user_ids)
            filtered = [u for u in filtered if u.id in allowed]
        filtered.sort(key=lambda u: (u.created_at, str(u.id)), reverse=True)
        total = len(filtered)
        start = (page - 1) * page_size
        return (filtered[start : start + page_size], total)


class FakeRefreshRepo(RefreshTokenRepositoryPort):
    def __init__(self) -> None:
        self.tokens: dict[str, RefreshTokenRecord] = {}

    async def create(self, record: RefreshTokenRecord) -> None:
        self.tokens[record.token_hash] = record

    async def consume_atomically(
        self, token_hash: str, now: datetime, replacement_id: UUID
    ) -> RefreshTokenRecord | None:
        rec = self.tokens.get(token_hash)
        if rec is None or rec.revoked_at is not None or rec.expires_at <= now:
            return None
        updated = RefreshTokenRecord(
            id=rec.id,
            user_id=rec.user_id,
            token_hash=rec.token_hash,
            family_id=rec.family_id,
            expires_at=rec.expires_at,
            revoked_at=now,
            replaced_by=replacement_id,
            created_at=rec.created_at,
        )
        self.tokens[token_hash] = updated
        return updated

    async def get_by_hash(self, token_hash: str) -> RefreshTokenRecord | None:
        return self.tokens.get(token_hash)

    async def revoke_family(self, family_id: UUID, now: datetime) -> None:
        for h, rec in list(self.tokens.items()):
            if rec.family_id == family_id and rec.revoked_at is None:
                self.tokens[h] = RefreshTokenRecord(
                    id=rec.id,
                    user_id=rec.user_id,
                    token_hash=rec.token_hash,
                    family_id=rec.family_id,
                    expires_at=rec.expires_at,
                    revoked_at=now,
                    replaced_by=rec.replaced_by,
                    created_at=rec.created_at,
                )

    async def revoke_all_for_user(self, user_id: UUID, now: datetime) -> None:
        for h, rec in list(self.tokens.items()):
            if rec.user_id == user_id and rec.revoked_at is None:
                self.tokens[h] = RefreshTokenRecord(
                    id=rec.id,
                    user_id=rec.user_id,
                    token_hash=rec.token_hash,
                    family_id=rec.family_id,
                    expires_at=rec.expires_at,
                    revoked_at=now,
                    replaced_by=rec.replaced_by,
                    created_at=rec.created_at,
                )


class FakeHasher(PasswordHasherPort):
    def __init__(self) -> None:
        self.verify_calls = 0

    async def hash(self, password: str) -> str:
        return f"hashed::{password}"

    async def verify(self, password: str, password_hash: str) -> bool:
        self.verify_calls += 1
        return password_hash == f"hashed::{password}"


class FakeTokenIssuer(TokenIssuerPort):
    def __init__(self) -> None:
        self.issued: list[tuple[UUID, Role]] = []

    def issue_access_token(self, user_id: UUID, role: Role) -> tuple[str, int]:
        self.issued.append((user_id, role))
        return f"jwt::{user_id}::{role.value}", 900


class FakeAuditLog(AuditLogPort):
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def _make_services():
    user_repo = FakeUserRepo()
    refresh_repo = FakeRefreshRepo()
    hasher = FakeHasher()
    issuer = FakeTokenIssuer()
    audit = FakeAuditLog()
    auth = AuthService(
        user_repo=user_repo,
        refresh_repo=refresh_repo,
        hasher=hasher,
        token_issuer=issuer,
        lock_config=LoginLockConfig(max_attempts=5, base_seconds=60, max_seconds=900),
    )
    admin = AdminService(user_repo=user_repo, refresh_repo=refresh_repo, audit_log=audit)
    return auth, admin, user_repo, refresh_repo, hasher, issuer, audit


@pytest.mark.asyncio
async def test_register_normalizes_email_and_rejects_duplicates():
    auth, *_ = _make_services()
    user = await auth.register("  Ana@Example.COM ", "SuperSecret123", "client")
    assert user.email == "ana@example.com"
    assert user.role == Role.CLIENT

    with pytest.raises(EmailAlreadyExistsError):
        await auth.register("ana@example.com", "AnotherSecret123", "event_owner")


@pytest.mark.asyncio
async def test_register_password_policy_and_forbidden_admin():
    auth, *_ = _make_services()

    with pytest.raises(ForbiddenRoleError):
        await auth.register("boss@example.com", "SuperSecret123", "admin")

    with pytest.raises(ValidationError):
        await auth.register("short@example.com", "short", "client")

    with pytest.raises(ValidationError):
        await auth.register("same@example.com", "same@example.com", "client")

    with pytest.raises(ValidationError):
        await auth.register("long@example.com", "a" * 129, "client")


@pytest.mark.asyncio
async def test_login_calls_dummy_hash_on_missing_user_and_blocks_progressively():
    auth, _, user_repo, _, hasher, _, _ = _make_services()
    await auth.register("user@example.com", "ValidPass1234", "event_owner")

    # Usuario inexistente igualmente invoca verify (mitigación timing)
    calls_before = hasher.verify_calls
    with pytest.raises(InvalidCredentialsError):
        await auth.login("nobody@example.com", "ValidPass1234")
    assert hasher.verify_calls == calls_before + 1

    # 5 fallos consecutivos -> bloqueo de 60s
    t0 = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)
    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            await auth.login("user@example.com", "WrongPass1234", now=t0)

    with pytest.raises(AccountLockedError) as exc_info:
        await auth.login("user@example.com", "ValidPass1234", now=t0 + timedelta(seconds=10))
    assert 45 <= exc_info.value.retry_after <= 60

    # Tras vencer el primer bloqueo, otros 5 fallos duplican a 120s
    t1 = t0 + timedelta(seconds=61)
    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            await auth.login("user@example.com", "WrongPass1234", now=t1)

    with pytest.raises(AccountLockedError) as exc_info2:
        await auth.login("user@example.com", "ValidPass1234", now=t1 + timedelta(seconds=1))
    assert 115 <= exc_info2.value.retry_after <= 120

    # Login exitoso tras vencer bloqueo reinicia contador
    t2 = t1 + timedelta(seconds=121)
    pair = await auth.login("user@example.com", "ValidPass1234", now=t2)
    assert pair.expires_in == 900
    assert pair.access_token.endswith("::event_owner")
    stored = await user_repo.get_by_email("user@example.com")
    assert stored is not None and stored.failed_login_count == 0 and stored.lock_level == 0


@pytest.mark.asyncio
async def test_refresh_rotation_reuse_revokes_family_and_rereads_role():
    auth, admin, user_repo, _, _, _, _ = _make_services()
    user = await auth.register("ana@example.com", "ValidPass1234", "client")
    admin_user = User(id=uuid4(), email="root@example.com", password_hash="x", role=Role.ADMIN)
    await user_repo.create(admin_user)

    pair1 = await auth.login("ana@example.com", "ValidPass1234")
    # Admin cambia rol de ana a event_owner
    await admin.update_role(
        actor_id=str(admin_user.id),
        actor_role=Role.ADMIN,
        target_user_id=user.id,
        new_role="event_owner",
        trace_id="trace-1",
    )

    # Refresh relee el rol nuevo
    pair2 = await auth.refresh(pair1.refresh_token)
    assert pair2.access_token.endswith("::event_owner")
    assert pair2.refresh_token != pair1.refresh_token

    # Reutilización de pair1 revoca toda la familia (incluido pair2)
    with pytest.raises(RefreshTokenReusedError):
        await auth.refresh(pair1.refresh_token)

    with pytest.raises(RefreshTokenReusedError):
        await auth.refresh(pair2.refresh_token)


@pytest.mark.asyncio
async def test_refresh_expired_and_logout_idempotent():
    auth, *_ = _make_services()
    await auth.register("ana@example.com", "ValidPass1234", "client")
    t0 = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)
    pair = await auth.login("ana@example.com", "ValidPass1234", now=t0)

    # Expirado (> 7 días)
    with pytest.raises(InvalidRefreshTokenError):
        await auth.refresh(pair.refresh_token, now=t0 + timedelta(days=8))

    # Logout idempotente
    await auth.logout(pair.refresh_token, now=t0 + timedelta(minutes=5))
    await auth.logout(pair.refresh_token, now=t0 + timedelta(minutes=6))
    with pytest.raises(RefreshTokenReusedError):
        await auth.refresh(pair.refresh_token, now=t0 + timedelta(minutes=7))


@pytest.mark.asyncio
async def test_admin_last_admin_protection_and_disable_revokes_sessions():
    auth, admin, user_repo, _, _, _, audit = _make_services()
    only_admin = User(id=uuid4(), email="admin@example.com", password_hash="hashed::ValidPass1234", role=Role.ADMIN)
    await user_repo.create(only_admin)
    client = await auth.register("cli@example.com", "ValidPass1234", "client")
    pair = await auth.login("cli@example.com", "ValidPass1234")

    # No puede degradar ni deshabilitar al último admin
    with pytest.raises(LastAdminProtectedError):
        await admin.update_role(str(only_admin.id), Role.ADMIN, only_admin.id, "client", "t-1")
    with pytest.raises(LastAdminProtectedError):
        await admin.update_status(str(only_admin.id), Role.ADMIN, only_admin.id, False, "t-2")

    # Usuario inexistente -> 404
    with pytest.raises(UserNotFoundError):
        await admin.update_role(str(only_admin.id), Role.ADMIN, uuid4(), "event_owner", "t-3")

    # Rol inválido -> ValidationError (422)
    with pytest.raises(ValidationError):
        await admin.update_role(str(only_admin.id), Role.ADMIN, client.id, "superboss", "t-4")

    # Deshabilitar cliente revoca refresh y bloquea login + registra auditoría
    updated = await admin.update_status(str(only_admin.id), Role.ADMIN, client.id, False, "t-5")
    assert updated.is_active is False
    assert len(audit.entries) == 1
    assert audit.entries[0].action == "user.status.updated"

    with pytest.raises(InvalidCredentialsError):
        await auth.login("cli@example.com", "ValidPass1234")
    with pytest.raises(RefreshTokenReusedError):
        await auth.refresh(pair.refresh_token)


@pytest.mark.asyncio
async def test_bootstrap_initial_admin_idempotent_and_warns_without_env(caplog):
    _, _, user_repo, _, hasher, _, _ = _make_services()

    with caplog.at_level(logging.WARNING):
        created = await bootstrap_initial_admin(user_repo, hasher, email=None, password=None)
    assert created is False
    assert "BOOTSTRAP_ADMIN" in caplog.text

    created1 = await bootstrap_initial_admin(user_repo, hasher, "admin@ticketera.local", "AdminSecret123!")
    created2 = await bootstrap_initial_admin(user_repo, hasher, "admin@ticketera.local", "AdminSecret123!")
    assert created1 is True
    assert created2 is False
    assert await user_repo.count_active_admins() == 1

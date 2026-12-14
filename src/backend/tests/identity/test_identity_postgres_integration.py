import asyncio
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from identity_app.application.auth_service import AuthService
from identity_app.domain.entities import Role
from identity_app.domain.exceptions import (
    InvalidRefreshTokenError,
    RefreshTokenReusedError,
)
from identity_app.infrastructure.db.repositories import (
    PostgresRefreshTokenRepository,
    PostgresUserRepository,
)
from identity_app.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager
from shared.jwt_factory import TestJWTFactory
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def _migration_url() -> str:
    return os.getenv(
        "DATABASE_MIGRATION_URL",
        "postgresql+asyncpg://admin:secret_password@localhost:5432/ticketera_db",
    )


def _service_url() -> str:
    return os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://identity_svc:identity_svc_pass@localhost:5432/ticketera_db",
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_alembic_upgrade_and_audit_log_append_only():
    identity_dir = Path("src/backend/identity").resolve()
    env = {**os.environ, "DATABASE_MIGRATION_URL": _migration_url()}
    res = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=identity_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    # Con rol identity_svc: INSERT en audit_log funciona, UPDATE y DELETE fallan
    engine = create_async_engine(_service_url())
    try:
        async with engine.begin() as conn:
            row_id = uuid4()
            await conn.execute(
                text(
                    "INSERT INTO identity.audit_log (id, actor_id, actor_role, action, resource_id) "
                    "VALUES (:id, 'admin-1', 'admin', 'test.action', 'res-1')"
                ),
                {"id": row_id},
            )
        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE identity.audit_log SET action = 'tampered' WHERE id = :id"),
                    {"id": row_id},
                )
        with pytest.raises(ProgrammingError):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM identity.audit_log WHERE id = :id"),
                    {"id": row_id},
                )
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_concurrent_refresh_only_one_succeeds():
    engine = create_async_engine(_service_url())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    km = JWTKeyManager(private_key_pem=TestJWTFactory().private_key_pem, kid="k-int")
    hasher = Argon2PasswordHasher()
    unique_email = f"race-{uuid4()}@example.com"

    try:
        async with session_factory() as session:
            auth = AuthService(
                user_repo=PostgresUserRepository(session),
                refresh_repo=PostgresRefreshTokenRepository(session),
                hasher=hasher,
                token_issuer=km,
            )
            await auth.register(unique_email, "ConcurrentPass123!", Role.CLIENT.value)
            await session.commit()
            pair = await auth.login(unique_email, "ConcurrentPass123!")
            await session.commit()

        async def _try_refresh():
            async with session_factory() as session:
                auth = AuthService(
                    user_repo=PostgresUserRepository(session),
                    refresh_repo=PostgresRefreshTokenRepository(session),
                    hasher=hasher,
                    token_issuer=km,
                )
                try:
                    res = await auth.refresh(pair.refresh_token)
                    await session.commit()
                    return ("ok", res.refresh_token)
                except RefreshTokenReusedError:
                    await session.commit()
                    return ("reused", None)
                except InvalidRefreshTokenError as exc:
                    await session.rollback()
                    return ("err", str(exc))

        results = await asyncio.gather(*[_try_refresh() for _ in range(10)])
        successes = [r for r in results if r[0] == "ok"]
        assert len(successes) == 1
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_list_users_filters_and_paginates():
    engine = create_async_engine(_service_url())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    hasher = Argon2PasswordHasher()
    tag = uuid4().hex[:8]
    mail_a = f"list-{tag}-cliente@example.com"
    mail_b = f"list-{tag}-owner@example.com"
    try:
        async with session_factory() as session:
            auth = AuthService(
                user_repo=PostgresUserRepository(session),
                refresh_repo=PostgresRefreshTokenRepository(session),
                hasher=hasher,
                token_issuer=JWTKeyManager(private_key_pem=TestJWTFactory().private_key_pem, kid="k-lst"),
            )
            await auth.register(mail_a, "ListPass12345!", Role.CLIENT.value)
            await auth.register(mail_b, "ListPass12345!", Role.EVENT_OWNER.value)
            await session.commit()

        async with session_factory() as session:
            repo = PostgresUserRepository(session)
            items, total = await repo.list_users(q=f"LIST-{tag}", page=1, page_size=10)
            assert total == 2
            assert {u.email for u in items} == {mail_a, mail_b}

            only_owner, owner_total = await repo.list_users(q=tag, role=Role.EVENT_OWNER, page=1, page_size=10)
            assert owner_total == 1
            assert only_owner[0].email == mail_b
    finally:
        await engine.dispose()

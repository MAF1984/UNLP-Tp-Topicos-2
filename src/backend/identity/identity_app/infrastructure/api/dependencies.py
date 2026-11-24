import os
from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from identity_app.application.admin_service import AdminService
from identity_app.application.auth_service import AuthService, LoginLockConfig
from identity_app.domain.entities import Role
from identity_app.domain.exceptions import ForbiddenRoleError, IdentityError
from identity_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresRefreshTokenRepository,
    PostgresUserRepository,
)
from identity_app.infrastructure.db.session import get_db_session
from identity_app.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager


class UnauthenticatedError(IdentityError):
    code = "UNAUTHENTICATED"
    status_code = 401


@dataclass(frozen=True)
class AuthenticatedClaims:
    user_id: UUID
    role: Role


_hasher = Argon2PasswordHasher()
_key_manager: JWTKeyManager | None = None


def set_key_manager(km: JWTKeyManager) -> None:
    global _key_manager
    _key_manager = km


def get_key_manager() -> JWTKeyManager:
    global _key_manager
    if _key_manager is None:
        _key_manager = JWTKeyManager.from_env()
    return _key_manager


def _lock_config_from_env() -> LoginLockConfig:
    return LoginLockConfig(
        max_attempts=int(os.getenv("LOGIN_LOCK_MAX_ATTEMPTS", "5")),
        base_seconds=int(os.getenv("LOGIN_LOCK_BASE_SECONDS", "60")),
        max_seconds=int(os.getenv("LOGIN_LOCK_MAX_SECONDS", "900")),
    )


def get_auth_service(
    session: AsyncSession = Depends(get_db_session),
    km: JWTKeyManager = Depends(get_key_manager),
) -> AuthService:
    return AuthService(
        user_repo=PostgresUserRepository(session),
        refresh_repo=PostgresRefreshTokenRepository(session),
        hasher=_hasher,
        token_issuer=km,
        lock_config=_lock_config_from_env(),
    )


def get_admin_service(
    session: AsyncSession = Depends(get_db_session),
) -> AdminService:
    return AdminService(
        user_repo=PostgresUserRepository(session),
        refresh_repo=PostgresRefreshTokenRepository(session),
        audit_log=PostgresAuditLogRepository(session),
    )


def get_current_claims(
    request: Request,
    km: JWTKeyManager = Depends(get_key_manager),
) -> AuthenticatedClaims:
    """Valida el JWT directamente (defensa en profundidad) e ignora headers X-User-*."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise UnauthenticatedError("Token de acceso requerido.")
    token = auth_header[7:].strip()
    if not token:
        raise UnauthenticatedError("Token de acceso requerido.")
    try:
        claims = km.verify_access_token(token)
        return AuthenticatedClaims(user_id=UUID(claims["sub"]), role=Role(claims["role"]))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise UnauthenticatedError("Token de acceso inválido o expirado.") from exc


def require_role(*allowed_roles: Role):
    def _checker(claims: AuthenticatedClaims = Depends(get_current_claims)) -> AuthenticatedClaims:
        if claims.role not in allowed_roles:
            raise ForbiddenRoleError("No posee permisos suficientes para esta operación.")
        return claims

    return _checker

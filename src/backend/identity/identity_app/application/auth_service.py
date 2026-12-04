import hashlib
import math
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from identity_app.application.ports import (
    PasswordHasherPort,
    RefreshTokenRepositoryPort,
    TokenIssuerPort,
    UserRepositoryPort,
)
from identity_app.domain.entities import (
    PUBLIC_REGISTRATION_ROLES,
    RefreshTokenRecord,
    Role,
    TokenPair,
    User,
)
from identity_app.domain.exceptions import (
    AccountLockedError,
    EmailAlreadyExistsError,
    ForbiddenRoleError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RefreshTokenReusedError,
    UserNotFoundError,
    ValidationError,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DUMMY_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHRmb3J0aW1pbmc$AAAAAAAAAAAAAAAAAAAAAA"
REFRESH_TOKEN_TTL_DAYS = 7


@dataclass(frozen=True)
class LoginLockConfig:
    max_attempts: int = 5
    base_seconds: int = 60
    max_seconds: int = 900


def normalize_email(raw_email: str) -> str:
    return raw_email.strip().lower()


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def validate_password(password: str, normalized_email: str) -> None:
    if len(password) < 10 or len(password) > 128:
        raise ValidationError("La contraseña debe tener entre 10 y 128 caracteres.")
    if password.strip().lower() == normalized_email:
        raise ValidationError("La contraseña no puede ser igual al email.")


class AuthService:
    def __init__(
        self,
        user_repo: UserRepositoryPort,
        refresh_repo: RefreshTokenRepositoryPort,
        hasher: PasswordHasherPort,
        token_issuer: TokenIssuerPort,
        lock_config: LoginLockConfig | None = None,
    ) -> None:
        self._user_repo = user_repo
        self._refresh_repo = refresh_repo
        self._hasher = hasher
        self._token_issuer = token_issuer
        self._lock_config = lock_config or LoginLockConfig()

    async def register(self, email: str, password: str, role: str = "client") -> User:
        normalized = normalize_email(email)
        if not _EMAIL_RE.match(normalized):
            raise ValidationError("Formato de email inválido.")
        validate_password(password, normalized)

        try:
            parsed_role = Role(role)
        except ValueError as exc:
            raise ValidationError("Rol inválido.") from exc

        if parsed_role not in PUBLIC_REGISTRATION_ROLES:
            raise ForbiddenRoleError("No está permitido registrarse directamente con rol admin.")

        existing = await self._user_repo.get_by_email(normalized)
        if existing is not None:
            raise EmailAlreadyExistsError("Ya existe un usuario con ese email.")

        pwd_hash = await self._hasher.hash(password)
        now = datetime.now(UTC)
        user = User(
            id=uuid4(),
            email=normalized,
            password_hash=pwd_hash,
            role=parsed_role,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        return await self._user_repo.create(user)

    async def login(self, email: str, password: str, now: datetime | None = None) -> TokenPair:
        current_time = now or datetime.now(UTC)
        normalized = normalize_email(email)
        user = await self._user_repo.get_by_email(normalized)

        if user is None:
            await self._hasher.verify(password, _DUMMY_HASH)
            raise InvalidCredentialsError("Credenciales inválidas.")

        if user.locked_until is not None and user.locked_until > current_time:
            retry_after = math.ceil((user.locked_until - current_time).total_seconds())
            raise AccountLockedError(retry_after=retry_after)

        if not user.is_active:
            await self._hasher.verify(password, _DUMMY_HASH)
            raise InvalidCredentialsError("Credenciales inválidas.")

        valid = await self._hasher.verify(password, user.password_hash)
        if not valid:
            user.failed_login_count += 1
            if user.failed_login_count >= self._lock_config.max_attempts:
                duration = min(
                    self._lock_config.base_seconds * (2 ** user.lock_level),
                    self._lock_config.max_seconds,
                )
                user.locked_until = current_time + timedelta(seconds=duration)
                user.failed_login_count = 0
                user.lock_level += 1
            user.updated_at = current_time
            await self._user_repo.update(user)
            raise InvalidCredentialsError("Credenciales inválidas.")

        if user.failed_login_count != 0 or user.lock_level != 0 or user.locked_until is not None:
            user.failed_login_count = 0
            user.lock_level = 0
            user.locked_until = None
            user.updated_at = current_time
            await self._user_repo.update(user)

        access_token, expires_in = self._token_issuer.issue_access_token(user.id, user.role)
        raw_refresh = secrets.token_urlsafe(32)
        record = RefreshTokenRecord(
            id=uuid4(),
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh),
            family_id=uuid4(),
            expires_at=current_time + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
            created_at=current_time,
        )
        await self._refresh_repo.create(record)
        return TokenPair(access_token=access_token, refresh_token=raw_refresh, expires_in=expires_in)

    async def refresh(self, raw_refresh_token: str, now: datetime | None = None) -> TokenPair:
        current_time = now or datetime.now(UTC)
        token_hash = hash_refresh_token(raw_refresh_token)
        new_record_id = uuid4()

        consumed = await self._refresh_repo.consume_atomically(
            token_hash=token_hash,
            now=current_time,
            replacement_id=new_record_id,
        )
        if consumed is None:
            existing = await self._refresh_repo.get_by_hash(token_hash)
            if existing is not None and existing.revoked_at is not None:
                await self._refresh_repo.revoke_family(existing.family_id, current_time)
                raise RefreshTokenReusedError("Reutilización de refresh token detectada.")
            raise InvalidRefreshTokenError("Refresh token inválido o expirado.")

        user = await self._user_repo.get_by_id(consumed.user_id)
        if user is None or not user.is_active:
            await self._refresh_repo.revoke_family(consumed.family_id, current_time)
            raise InvalidRefreshTokenError("Usuario inactivo o inexistente.")

        access_token, expires_in = self._token_issuer.issue_access_token(user.id, user.role)
        new_raw_refresh = secrets.token_urlsafe(32)
        new_record = RefreshTokenRecord(
            id=new_record_id,
            user_id=user.id,
            token_hash=hash_refresh_token(new_raw_refresh),
            family_id=consumed.family_id,
            expires_at=current_time + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
            created_at=current_time,
        )
        await self._refresh_repo.create(new_record)
        return TokenPair(access_token=access_token, refresh_token=new_raw_refresh, expires_in=expires_in)

    async def logout(self, raw_refresh_token: str, now: datetime | None = None) -> None:
        current_time = now or datetime.now(UTC)
        token_hash = hash_refresh_token(raw_refresh_token)
        existing = await self._refresh_repo.get_by_hash(token_hash)
        if existing is not None:
            await self._refresh_repo.revoke_family(existing.family_id, current_time)

    async def get_profile(self, user_id: UUID) -> User:
        user = await self._user_repo.get_by_id(user_id)
        if user is None:
            raise UserNotFoundError("Usuario no encontrado.")
        return user

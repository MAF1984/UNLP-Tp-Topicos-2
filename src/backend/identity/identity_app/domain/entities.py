from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4


class Role(StrEnum):
    ADMIN = "admin"
    EVENT_OWNER = "event_owner"
    CLIENT = "client"


PUBLIC_REGISTRATION_ROLES = frozenset({Role.CLIENT, Role.EVENT_OWNER})


@dataclass
class User:
    id: UUID
    email: str
    password_hash: str
    role: Role
    is_active: bool = True
    failed_login_count: int = 0
    lock_level: int = 0
    locked_until: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class RefreshTokenRecord:
    id: UUID
    user_id: UUID
    token_hash: str
    family_id: UUID
    expires_at: datetime
    revoked_at: datetime | None = None
    replaced_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str = "bearer"


@dataclass(frozen=True)
class AuditEntry:
    actor_id: str
    actor_role: str
    action: str
    resource_id: str
    previous_state: dict[str, Any] | None
    new_state: dict[str, Any] | None
    trace_id: str | None = None
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

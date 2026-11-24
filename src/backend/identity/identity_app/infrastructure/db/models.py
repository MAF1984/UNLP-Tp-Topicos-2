from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlmodel import Field, SQLModel


class UserModel(SQLModel, table=True):
    __tablename__ = "users"
    __table_args__ = {"schema": "identity"}

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    email: str = Field(max_length=255, nullable=False)
    password_hash: str = Field(max_length=255, nullable=False)
    role: str = Field(max_length=32, nullable=False)
    is_active: bool = Field(default=True, nullable=False)
    failed_login_count: int = Field(default=0, nullable=False)
    lock_level: int = Field(default=0, nullable=False)
    locked_until: datetime | None = Field(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )


class RefreshTokenModel(SQLModel, table=True):
    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": "identity"}

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key="identity.users.id", nullable=False)
    token_hash: str = Field(max_length=64, unique=True, nullable=False)
    family_id: UUID = Field(index=True, nullable=False)
    expires_at: datetime = Field(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    revoked_at: datetime | None = Field(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    replaced_by: UUID | None = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )


class AuditLogModel(SQLModel, table=True):
    __tablename__ = "audit_log"
    __table_args__ = {"schema": "identity"}

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    actor_id: str = Field(max_length=64, nullable=False)
    actor_role: str = Field(max_length=32, nullable=False)
    action: str = Field(max_length=64, nullable=False)
    resource_id: str = Field(max_length=64, nullable=False)
    previous_state: dict[str, Any] | None = Field(
        default=None, sa_column=sa.Column(postgresql.JSONB(), nullable=True)
    )
    new_state: dict[str, Any] | None = Field(
        default=None, sa_column=sa.Column(postgresql.JSONB(), nullable=True)
    )
    trace_id: str | None = Field(default=None, max_length=128)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )

from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC)


class EventModel(SQLModel, table=True):
    __tablename__ = "events"
    __table_args__ = {"schema": "catalog"}

    id: UUID = Field(
        default_factory=uuid4,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    )
    owner_id: UUID = Field(
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), nullable=False),
    )
    title: str = Field(sa_column=sa.Column(sa.String(200), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    category: str = Field(sa_column=sa.Column(sa.String(64), nullable=False))
    status: str = Field(default="DRAFT", sa_column=sa.Column(sa.String(16), nullable=False))
    starts_at: datetime = Field(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    ends_at: datetime = Field(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    venue_name: str = Field(sa_column=sa.Column(sa.String(200), nullable=False))
    venue_address: str = Field(sa_column=sa.Column(sa.String(300), nullable=False))
    venue_city: str = Field(sa_column=sa.Column(sa.String(120), nullable=False))
    participants: list = Field(
        default_factory=list,
        sa_column=sa.Column(postgresql.JSONB(), nullable=False),
    )
    requires_queue: bool = Field(
        default=False,
        sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    published_at: datetime | None = Field(
        default=None,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True),
    )
    cancelled_at: datetime | None = Field(
        default=None,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )


class InventorySectionModel(SQLModel, table=True):
    __tablename__ = "inventory_sections"
    __table_args__ = {"schema": "catalog"}

    id: UUID = Field(
        default_factory=uuid4,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    )
    event_id: UUID = Field(
        sa_column=sa.Column(
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog.events.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    name: str = Field(sa_column=sa.Column(sa.String(120), nullable=False))
    section_type: str = Field(sa_column=sa.Column(sa.String(16), nullable=False))
    price_cents: int = Field(sa_column=sa.Column(sa.Integer(), nullable=False))
    currency: str = Field(default="ARS", sa_column=sa.Column(sa.String(3), nullable=False))
    capacity: int = Field(sa_column=sa.Column(sa.Integer(), nullable=False))
    max_per_order: int = Field(sa_column=sa.Column(sa.Integer(), nullable=False))
    created_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )


class SeatModel(SQLModel, table=True):
    __tablename__ = "seats"
    __table_args__ = {"schema": "catalog"}

    id: UUID = Field(
        default_factory=uuid4,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    )
    section_id: UUID = Field(
        sa_column=sa.Column(
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog.inventory_sections.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    row_label: str = Field(sa_column=sa.Column(sa.String(16), nullable=False))
    seat_number: int = Field(sa_column=sa.Column(sa.Integer(), nullable=False))
    coord_x: int = Field(default=0, sa_column=sa.Column(sa.Integer(), nullable=False))
    coord_y: int = Field(default=0, sa_column=sa.Column(sa.Integer(), nullable=False))


class AuditLogModel(SQLModel, table=True):
    __tablename__ = "audit_log"
    __table_args__ = {"schema": "catalog"}

    id: UUID = Field(
        default_factory=uuid4,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    )
    actor_id: UUID | None = Field(
        default=None,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), nullable=True),
    )
    action: str = Field(sa_column=sa.Column(sa.String(64), nullable=False))
    resource_type: str = Field(sa_column=sa.Column(sa.String(32), nullable=False))
    resource_id: str = Field(sa_column=sa.Column(sa.String(64), nullable=False))
    previous_state: dict | None = Field(
        default=None,
        sa_column=sa.Column(postgresql.JSONB(), nullable=True),
    )
    new_state: dict | None = Field(
        default=None,
        sa_column=sa.Column(postgresql.JSONB(), nullable=True),
    )
    trace_id: str | None = Field(
        default=None,
        sa_column=sa.Column(sa.String(128), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )


class OutboxModel(SQLModel, table=True):
    __tablename__ = "outbox"
    __table_args__ = {"schema": "catalog"}

    id: UUID = Field(
        default_factory=uuid4,
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    )
    event_type: str = Field(sa_column=sa.Column(sa.String(100), nullable=False))
    aggregate_id: UUID = Field(
        sa_column=sa.Column(postgresql.UUID(as_uuid=True), nullable=False),
    )
    payload: dict = Field(sa_column=sa.Column(postgresql.JSONB(), nullable=False))
    published_at: datetime | None = Field(
        default=None,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=_utcnow,
        sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False),
    )
    # `seq` lo genera la base (IDENTITY, migración 0002): no se declara aquí para que el INSERT no lo envíe.
    trace_id: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    attempts: int = Field(
        default=0,
        sa_column=sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    last_error: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))

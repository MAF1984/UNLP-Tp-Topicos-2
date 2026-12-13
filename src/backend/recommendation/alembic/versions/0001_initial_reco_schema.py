"""Esquema inicial de Recommendation Service (reco, ADR 007 rev. 2).

Revision ID: 0001_initial_reco_schema
Revises:
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_reco_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "reco"


def upgrade() -> None:
    op.create_table(
        "inbox_events",
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("consumer", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.PrimaryKeyConstraint("message_id", "consumer"),
        schema=SCHEMA,
    )

    op.create_table(
        "event_projections",
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("category", sa.String(length=120), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("venue_city", sa.String(length=120), server_default="", nullable=False),
        sa.Column("participants", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("embedding", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("purchase_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_reco_event_projections_status_starts_at",
        "event_projections",
        ["status", "starts_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "user_purchases",
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("order_id", sa.String(length=128), nullable=False),
        sa.Column("purchased_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("category", sa.String(length=120), server_default="", nullable=False),
        sa.Column("owner_id", sa.String(length=128), server_default="", nullable=False),
        sa.Column("participants", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.PrimaryKeyConstraint("user_id", "event_id", "order_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_reco_user_purchases_user_id",
        "user_purchases",
        ["user_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("personalization_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        schema=SCHEMA,
    )

    op.create_table(
        "event_copurchases",
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("related_event_id", sa.String(length=128), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.PrimaryKeyConstraint("event_id", "related_event_id"),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("event_copurchases", schema=SCHEMA)
    op.drop_table("user_preferences", schema=SCHEMA)
    op.drop_index("ix_reco_user_purchases_user_id", table_name="user_purchases", schema=SCHEMA)
    op.drop_table("user_purchases", schema=SCHEMA)
    op.drop_index("ix_reco_event_projections_status_starts_at", table_name="event_projections", schema=SCHEMA)
    op.drop_table("event_projections", schema=SCHEMA)
    op.drop_table("inbox_events", schema=SCHEMA)

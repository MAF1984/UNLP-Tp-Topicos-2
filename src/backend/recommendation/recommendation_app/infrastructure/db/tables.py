"""Definición de tablas SQLAlchemy Core para el esquema reco (ADR 001 / ADR 007 rev. 2)."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

SCHEMA = "reco"
metadata = sa.MetaData(schema=SCHEMA)

inbox_events = sa.Table(
    "inbox_events",
    metadata,
    sa.Column("message_id", sa.String(128), primary_key=True),
    sa.Column("consumer", sa.String(64), primary_key=True),
    sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
)

event_projections = sa.Table(
    "event_projections",
    metadata,
    sa.Column("event_id", sa.String(128), primary_key=True),
    sa.Column("title", sa.String(300), nullable=False),
    sa.Column("description", sa.Text(), server_default="", nullable=False),
    sa.Column("category", sa.String(120), nullable=False),
    sa.Column("owner_id", sa.String(128), nullable=False),
    sa.Column("venue_city", sa.String(120), server_default="", nullable=False),
    sa.Column("participants", JSONB(), server_default="[]", nullable=False),
    sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("embedding", JSONB(), server_default="[]", nullable=False),
    sa.Column("purchase_count", sa.Integer(), server_default="0", nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
)

user_purchases = sa.Table(
    "user_purchases",
    metadata,
    sa.Column("user_id", sa.String(128), primary_key=True),
    sa.Column("event_id", sa.String(128), primary_key=True),
    sa.Column("order_id", sa.String(128), primary_key=True),
    sa.Column("purchased_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    sa.Column("category", sa.String(120), server_default="", nullable=False),
    sa.Column("owner_id", sa.String(128), server_default="", nullable=False),
    sa.Column("participants", JSONB(), server_default="[]", nullable=False),
)

user_preferences = sa.Table(
    "user_preferences",
    metadata,
    sa.Column("user_id", sa.String(128), primary_key=True),
    sa.Column("personalization_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
)

event_copurchases = sa.Table(
    "event_copurchases",
    metadata,
    sa.Column("event_id", sa.String(128), primary_key=True),
    sa.Column("related_event_id", sa.String(128), primary_key=True),
    sa.Column("score", sa.Float(), nullable=False),
    sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
)

"""Initial catalog schema, inventory tables, audit_log, outbox, and least-privilege role.

Revision ID: 0001_initial_catalog
Revises:
Create Date: 2026-11-23
"""

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial_catalog"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS catalog")

    op.create_table(
        "events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'DRAFT'")),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("venue_name", sa.String(length=200), nullable=False),
        sa.Column("venue_address", sa.String(length=300), nullable=False),
        sa.Column("venue_city", sa.String(length=120), nullable=False),
        sa.Column(
            "participants",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'CANCELLED')",
            name="ck_catalog_events_status",
        ),
        sa.CheckConstraint("ends_at > starts_at", name="ck_catalog_events_dates"),
        schema="catalog",
    )
    op.create_index(
        "ix_catalog_events_status_starts_id",
        "events",
        ["status", "starts_at", "id"],
        schema="catalog",
    )
    op.create_index(
        "ix_catalog_events_owner_id",
        "events",
        ["owner_id"],
        schema="catalog",
    )

    op.create_table(
        "inventory_sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog.events.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("section_type", sa.String(length=16), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column(
            "currency",
            sa.String(length=3),
            nullable=False,
            server_default=sa.text("'ARS'"),
        ),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("max_per_order", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "section_type IN ('NUMBERED', 'GENERAL')",
            name="ck_catalog_sections_type",
        ),
        sa.CheckConstraint("price_cents >= 0", name="ck_catalog_sections_price"),
        sa.CheckConstraint("capacity >= 1", name="ck_catalog_sections_capacity"),
        sa.CheckConstraint(
            "max_per_order >= 1 AND max_per_order <= capacity AND max_per_order <= 20",
            name="ck_catalog_sections_max_per_order",
        ),
        schema="catalog",
    )
    op.create_index(
        "uq_catalog_sections_event_name",
        "inventory_sections",
        ["event_id", sa.text("lower(btrim(name))")],
        unique=True,
        schema="catalog",
    )

    op.create_table(
        "seats",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "section_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog.inventory_sections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("row_label", sa.String(length=16), nullable=False),
        sa.Column("seat_number", sa.Integer(), nullable=False),
        sa.Column("coord_x", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("coord_y", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("seat_number >= 1", name="ck_catalog_seats_number"),
        sa.UniqueConstraint(
            "section_id",
            "row_label",
            "seat_number",
            name="uq_catalog_seats_section_row_num",
        ),
        schema="catalog",
    )
    op.create_index(
        "ix_catalog_seats_section_id",
        "seats",
        ["section_id"],
        schema="catalog",
    )

    op.create_table(
        "audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=False),
        sa.Column("previous_state", postgresql.JSONB(), nullable=True),
        sa.Column("new_state", postgresql.JSONB(), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema="catalog",
    )

    op.create_table(
        "outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema="catalog",
    )
    op.create_index(
        "ix_catalog_outbox_pending",
        "outbox",
        ["published_at", "created_at"],
        schema="catalog",
    )

    svc_pass = os.getenv("CATALOG_DB_PASSWORD", "catalog_svc_pass").replace("'", "''")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'catalog_svc') THEN
                CREATE ROLE catalog_svc LOGIN PASSWORD '{svc_pass}';
            ELSE
                ALTER ROLE catalog_svc WITH LOGIN PASSWORD '{svc_pass}';
            END IF;
        END
        $$;
        """
    )
    op.execute("REVOKE ALL ON SCHEMA public FROM catalog_svc")
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA catalog TO catalog_svc")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "catalog.events, catalog.inventory_sections, catalog.seats TO catalog_svc"
    )
    op.execute("REVOKE ALL ON catalog.audit_log FROM catalog_svc")
    op.execute("GRANT SELECT, INSERT ON catalog.audit_log TO catalog_svc")
    op.execute("REVOKE ALL ON catalog.outbox FROM catalog_svc")
    op.execute("GRANT SELECT, INSERT, UPDATE ON catalog.outbox TO catalog_svc")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'catalog_svc') THEN
                REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA catalog FROM catalog_svc;
                REVOKE USAGE ON SCHEMA catalog FROM catalog_svc;
            END IF;
        END
        $$;
        """
    )
    op.drop_index("ix_catalog_outbox_pending", table_name="outbox", schema="catalog")
    op.drop_table("outbox", schema="catalog")
    op.drop_table("audit_log", schema="catalog")
    op.drop_index("ix_catalog_seats_section_id", table_name="seats", schema="catalog")
    op.drop_table("seats", schema="catalog")
    op.drop_index("uq_catalog_sections_event_name", table_name="inventory_sections", schema="catalog")
    op.drop_table("inventory_sections", schema="catalog")
    op.drop_index("ix_catalog_events_owner_id", table_name="events", schema="catalog")
    op.drop_index("ix_catalog_events_status_starts_id", table_name="events", schema="catalog")
    op.drop_table("events", schema="catalog")

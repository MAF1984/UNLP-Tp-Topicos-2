"""Initial identity schema, tables, and least-privilege role.

Revision ID: 0001_initial_identity
Revises:
Create Date: 2026-11-23
"""

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial_identity"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS identity")

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("lock_level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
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
        schema="identity",
    )
    op.create_index(
        "uq_identity_users_email_lower",
        "users",
        [sa.text("lower(email)")],
        unique=True,
        schema="identity",
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema="identity",
    )
    op.create_index(
        "ix_identity_refresh_tokens_family_id",
        "refresh_tokens",
        ["family_id"],
        schema="identity",
    )

    op.create_table(
        "audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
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
        schema="identity",
    )

    svc_pass = os.getenv("IDENTITY_DB_PASSWORD", "identity_svc_pass").replace("'", "''")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_svc') THEN
                CREATE ROLE identity_svc LOGIN PASSWORD '{svc_pass}';
            END IF;
        END
        $$;
        """
    )
    op.execute("REVOKE ALL ON SCHEMA public FROM identity_svc")
    op.execute("GRANT USAGE ON SCHEMA identity TO identity_svc")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON identity.users, identity.refresh_tokens TO identity_svc"
    )
    op.execute("REVOKE ALL ON identity.audit_log FROM identity_svc")
    op.execute("GRANT SELECT, INSERT ON identity.audit_log TO identity_svc")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_svc') THEN
                REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA identity FROM identity_svc;
                REVOKE USAGE ON SCHEMA identity FROM identity_svc;
            END IF;
        END
        $$;
        """
    )
    op.drop_table("audit_log", schema="identity")
    op.drop_index("ix_identity_refresh_tokens_family_id", table_name="refresh_tokens", schema="identity")
    op.drop_table("refresh_tokens", schema="identity")
    op.drop_index("uq_identity_users_email_lower", table_name="users", schema="identity")
    op.drop_table("users", schema="identity")

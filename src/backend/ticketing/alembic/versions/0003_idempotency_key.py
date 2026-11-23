"""Idempotency-Key en PostgreSQL (D4, D6, ADR 002): una fila por (usuario, método, ruta, clave).

`locked_until` y `created_at` los provee el puerto Clock (ningún DEFAULT usa now()); la retención de 24 h se evalúa
contra `created_at` y la limpia el ciclo de fondo de D12.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-23
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE idempotency_key (
            user_id         uuid NOT NULL,
            method          text NOT NULL,
            route           text NOT NULL,
            key             text NOT NULL,
            request_hash    text NOT NULL,
            status          text NOT NULL CHECK (status IN ('IN_PROGRESS', 'COMPLETED')),
            response_status integer,
            response_body   jsonb,
            locked_until    timestamptz NOT NULL,
            created_at      timestamptz NOT NULL,
            PRIMARY KEY (user_id, method, route, key)
        )"""
    )
    op.execute("CREATE INDEX ix_idempotency_key_created ON idempotency_key (created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS idempotency_key")

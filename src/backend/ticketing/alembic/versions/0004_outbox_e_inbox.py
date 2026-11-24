"""Outbox transaccional e inbox idempotente (D9, ADR 009).

El Outbox se escribe en la misma transacción que el cambio de estado; el relay publica las filas sin `published_at`
(FOR UPDATE SKIP LOCKED). El inbox deduplica por (message_id, consumer) dentro de la transacción del efecto.
Los instantes los provee el puerto Clock: ningún DEFAULT usa now().

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-23
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE outbox (
            id           uuid PRIMARY KEY,
            seq          bigint GENERATED ALWAYS AS IDENTITY,
            aggregate_id text NOT NULL,
            type         text NOT NULL,
            payload      jsonb NOT NULL,
            trace_id     text NOT NULL,
            created_at   timestamptz NOT NULL,
            published_at timestamptz,
            attempts     integer NOT NULL DEFAULT 0,
            last_error   text
        )"""
    )
    # Polling del relay: solo las filas pendientes, en orden de alta. `seq` ordena los eventos de una misma
    # transacción (comparten created_at, porque el tiempo viene del Clock) sin depender de now() de la base.
    op.execute("CREATE INDEX ix_outbox_pending ON outbox (seq) WHERE published_at IS NULL")
    op.execute(
        """CREATE TABLE inbox (
            message_id  text NOT NULL,
            consumer    text NOT NULL,
            received_at timestamptz NOT NULL,
            PRIMARY KEY (message_id, consumer)
        )"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS inbox")
    op.execute("DROP TABLE IF EXISTS outbox")

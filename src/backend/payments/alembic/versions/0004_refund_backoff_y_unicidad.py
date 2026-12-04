"""Backoff del reintento de reembolsos y un solo refund activo por pago.

- `attempts` y `next_attempt_at`: cada intento fallido a la pasarela suma uno y programa el próximo con backoff
  exponencial y techo; `next_attempt_at` NULL significa "todavía sin intentos" (rige el tiempo de gracia).
- `uq_refund_active`: índice único parcial sobre `payment_id` para los refunds que no están FAILED. Impide que dos
  solicitudes distintas de reembolso de un mismo pago (por ejemplo en paralelo) lleguen a la pasarela; los FAILED no
  cuentan, así que pueden registrarse tantos rechazos como haga falta.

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
    op.execute("ALTER TABLE refund ADD COLUMN attempts integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE refund ADD COLUMN next_attempt_at timestamptz")
    op.execute("CREATE UNIQUE INDEX uq_refund_active ON refund (payment_id) WHERE status <> 'FAILED'")
    op.execute("DROP INDEX IF EXISTS ix_refund_pending")
    op.execute(
        "CREATE INDEX ix_refund_pending ON refund (COALESCE(next_attempt_at, created_at)) WHERE status = 'PENDING'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_refund_pending")
    op.execute("CREATE INDEX ix_refund_pending ON refund (created_at) WHERE status = 'PENDING'")
    op.execute("DROP INDEX IF EXISTS uq_refund_active")
    op.execute("ALTER TABLE refund DROP COLUMN next_attempt_at")
    op.execute("ALTER TABLE refund DROP COLUMN attempts")

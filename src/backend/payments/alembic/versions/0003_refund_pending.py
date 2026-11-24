"""El refund de Payments nace PENDING (no REQUESTED) y se puede retomar si el proceso cae a mitad de camino.

El flujo es de tres pasos (D7, D11): transacción 1 (inbox + refund PENDING), llamada idempotente a la pasarela fuera
de transacción y transacción 2 (resultado + Outbox). Un refund PENDING viejo se retoma con el mismo refund_id; el índice
parcial acelera esa búsqueda.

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
    op.execute("ALTER TABLE refund DROP CONSTRAINT refund_status_check")
    op.execute("UPDATE refund SET status = 'PENDING' WHERE status = 'REQUESTED'")
    op.execute(
        "ALTER TABLE refund ADD CONSTRAINT refund_status_check CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED'))"
    )
    op.execute("CREATE INDEX ix_refund_pending ON refund (created_at) WHERE status = 'PENDING'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_refund_pending")
    op.execute("ALTER TABLE refund DROP CONSTRAINT refund_status_check")
    op.execute("UPDATE refund SET status = 'REQUESTED' WHERE status = 'PENDING'")
    op.execute(
        "ALTER TABLE refund ADD CONSTRAINT refund_status_check CHECK (status IN ('REQUESTED', 'COMPLETED', 'FAILED'))"
    )

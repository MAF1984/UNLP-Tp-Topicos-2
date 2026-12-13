"""Flujo de devoluciones con aprobación administrativa, auditoría y `event_sale.starts_at` (ADR 008 rev. 2).

- `event_sale.starts_at`: fecha de inicio del evento proyectada para validar la ventana de devolución (48 h).
- `orders.status`: agrega estado `REFUNDED`.
- `ticket.status`: agrega estados `REFUND_IN_PROGRESS` y `REFUNDED`.
- `refund`: extiende con `user_id`, `event_id`, `kind`, `version`, `decided_by`, `decided_at`, `decision_note`,
  migra filas previas `REQUESTED` (pagos tardíos) a `REFUND_IN_PROGRESS` + `kind='LATE_PAYMENT'`,
  amplía el CHECK de estados y agrega el índice único parcial `uq_refund_active_order` (un refund activo por orden).
- `refund_audit_log`: auditoría append-only de solicitudes, decisiones y cierres (timestamps provistos por Clock).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE event_sale ADD COLUMN starts_at timestamptz")

    # orders.status: sumar REFUNDED
    op.execute("ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_status_check")
    op.execute(
        "ALTER TABLE orders ADD CONSTRAINT orders_status_check CHECK (status IN "
        "('PENDING_PAYMENT', 'PAID', 'FAILED', 'EXPIRED', 'FAILED_LATE_PAYMENT', 'REFUNDED'))"
    )

    # ticket.status: sumar REFUND_IN_PROGRESS y REFUNDED
    op.execute("ALTER TABLE ticket DROP CONSTRAINT IF EXISTS ticket_status_check")
    op.execute(
        "ALTER TABLE ticket ADD CONSTRAINT ticket_status_check CHECK (status IN "
        "('ISSUED', 'CANCELLED', 'REFUND_IN_PROGRESS', 'REFUNDED'))"
    )

    # refund: nuevas columnas, migración de filas previas y nuevo CHECK + índice único parcial
    op.execute("ALTER TABLE refund ADD COLUMN user_id uuid")
    op.execute("ALTER TABLE refund ADD COLUMN event_id uuid")
    op.execute(
        "ALTER TABLE refund ADD COLUMN kind text NOT NULL DEFAULT 'LATE_PAYMENT' "
        "CHECK (kind IN ('CUSTOMER_REQUEST', 'EVENT_CANCELLED', 'LATE_PAYMENT'))"
    )
    op.execute("ALTER TABLE refund ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version >= 1)")
    op.execute("ALTER TABLE refund ADD COLUMN decided_by uuid")
    op.execute("ALTER TABLE refund ADD COLUMN decided_at timestamptz")
    op.execute("ALTER TABLE refund ADD COLUMN decision_note text")

    op.execute("ALTER TABLE refund DROP CONSTRAINT IF EXISTS refund_status_check")
    op.execute("UPDATE refund SET status = 'REFUND_IN_PROGRESS' WHERE status = 'REQUESTED'")
    op.execute(
        "ALTER TABLE refund ADD CONSTRAINT refund_status_check CHECK (status IN "
        "('REQUESTED', 'REFUND_IN_PROGRESS', 'COMPLETED', 'REJECTED', 'FAILED'))"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_refund_active_order ON refund (order_id) "
        "WHERE status IN ('REQUESTED', 'REFUND_IN_PROGRESS')"
    )
    op.execute("CREATE INDEX ix_refund_user ON refund (user_id)")
    op.execute("CREATE INDEX ix_refund_status_created ON refund (status, created_at DESC)")

    # refund_audit_log: registro append-only sin DEFAULT now() (Clock provee created_at)
    op.execute(
        """CREATE TABLE refund_audit_log (
            audit_id   uuid PRIMARY KEY,
            refund_id  uuid NOT NULL REFERENCES refund (refund_id) ON DELETE CASCADE,
            order_id   uuid NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
            actor_id   uuid,
            actor_role text NOT NULL,
            action     text NOT NULL CHECK (action IN
                           ('REQUESTED', 'APPROVED', 'REJECTED', 'AUTO_CANCELLED', 'COMPLETED', 'FAILED')),
            note       text,
            created_at timestamptz NOT NULL
        )"""
    )
    op.execute("CREATE INDEX ix_refund_audit_refund ON refund_audit_log (refund_id, created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS refund_audit_log CASCADE")
    op.execute("DROP INDEX IF EXISTS ix_refund_status_created")
    op.execute("DROP INDEX IF EXISTS ix_refund_user")
    op.execute("DROP INDEX IF EXISTS uq_refund_active_order")
    op.execute("ALTER TABLE refund DROP CONSTRAINT IF EXISTS refund_status_check")
    op.execute("UPDATE refund SET status = 'REQUESTED' WHERE status = 'REFUND_IN_PROGRESS'")
    op.execute("DELETE FROM refund WHERE status = 'REJECTED'")
    op.execute(
        "ALTER TABLE refund ADD CONSTRAINT refund_status_check CHECK (status IN ('REQUESTED', 'COMPLETED', 'FAILED'))"
    )
    for col in ("decision_note", "decided_at", "decided_by", "version", "kind", "event_id", "user_id"):
        op.execute(f"ALTER TABLE refund DROP COLUMN IF EXISTS {col}")

    op.execute("ALTER TABLE ticket DROP CONSTRAINT IF EXISTS ticket_status_check")
    op.execute("UPDATE ticket SET status = 'ISSUED' WHERE status = 'REFUND_IN_PROGRESS'")
    op.execute("UPDATE ticket SET status = 'CANCELLED' WHERE status = 'REFUNDED'")
    op.execute("ALTER TABLE ticket ADD CONSTRAINT ticket_status_check CHECK (status IN ('ISSUED', 'CANCELLED'))")

    op.execute("ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_status_check")
    op.execute("UPDATE orders SET status = 'PAID' WHERE status = 'REFUNDED'")
    op.execute(
        "ALTER TABLE orders ADD CONSTRAINT orders_status_check CHECK (status IN "
        "('PENDING_PAYMENT', 'PAID', 'FAILED', 'EXPIRED', 'FAILED_LATE_PAYMENT'))"
    )

    op.execute("ALTER TABLE event_sale DROP COLUMN IF EXISTS starts_at")

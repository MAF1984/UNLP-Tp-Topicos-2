"""Órdenes, tickets y reembolsos de Ticketing (D4, D7, D10).

- `orders`: una orden por hold (UNIQUE hold_id); `payment_attempts` y `next_payment_attempt_at` sostienen el reintento
  acotado del inicio de pago (con el lease del claim); `failure_reason` y `failure_detail` explican un FAILED.
- `ticket`: uno por asiento y uno por cada entrada de zona.
- `refund`: el reembolso que Ticketing solicita ante un pago tardío o sobre una orden final; `refund_id` determinístico.
Los instantes los provee el puerto Clock (ningún DEFAULT usa now()).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-23
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = [
    """CREATE TABLE orders (
        order_id                uuid PRIMARY KEY,
        hold_id                 uuid NOT NULL UNIQUE REFERENCES hold (hold_id),
        user_id                 uuid NOT NULL,
        status                  text NOT NULL CHECK (status IN
                                    ('PENDING_PAYMENT', 'PAID', 'FAILED', 'EXPIRED', 'FAILED_LATE_PAYMENT')),
        total_minor             bigint NOT NULL CHECK (total_minor >= 0),
        currency                char(3) NOT NULL,
        payment_id              text,
        payment_attempts        integer NOT NULL DEFAULT 0,
        next_payment_attempt_at timestamptz,
        failure_reason          text,
        failure_detail          text,
        version                 integer NOT NULL DEFAULT 1,
        created_at              timestamptz NOT NULL
    )""",
    # Búsqueda del reintento de pago: solo órdenes pendientes y sin pago registrado
    "CREATE INDEX ix_orders_payment_retry ON orders (next_payment_attempt_at) "
    "WHERE status = 'PENDING_PAYMENT' AND payment_id IS NULL",
    "CREATE INDEX ix_orders_user ON orders (user_id)",
    """CREATE TABLE ticket (
        ticket_id uuid PRIMARY KEY,
        order_id  uuid NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
        seat_id   uuid,
        zone_id   uuid,
        status    text NOT NULL CHECK (status IN ('ISSUED', 'CANCELLED')),
        CHECK (seat_id IS NOT NULL OR zone_id IS NOT NULL)
    )""",
    "CREATE INDEX ix_ticket_order ON ticket (order_id)",
    """CREATE TABLE refund (
        refund_id  uuid PRIMARY KEY,
        order_id   uuid NOT NULL REFERENCES orders (order_id),
        payment_id text NOT NULL,
        status     text NOT NULL CHECK (status IN ('REQUESTED', 'COMPLETED', 'FAILED')),
        reason     text,
        created_at timestamptz NOT NULL
    )""",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in ("refund", "ticket", "orders"):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")

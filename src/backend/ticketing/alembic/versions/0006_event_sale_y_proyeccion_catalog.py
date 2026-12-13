"""Proyección de Catalog: `event_sale`, `zone_inventory.capacity_event_at` e índice de órdenes (D7, D9, D10).

- `event_sale`: estado de venta (ON_SALE / CANCELLED) y `last_event_at`, el `occurred_at` del último evento
  de estado aplicado, para ignorar reentregas atrasadas.
- `zone_inventory.capacity_event_at`: `occurred_at` del último `capacity_changed` aplicado a la zona.
- `ix_orders_user_created`: sostiene `GET /orders` (más recientes primero, desempate por order_id).
Es expand-only: sin `event_sale` el comportamiento de holds no cambia. Los instantes los provee el puerto Clock.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-12
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE event_sale (
            event_id      uuid PRIMARY KEY,
            status        text NOT NULL CHECK (status IN ('ON_SALE', 'CANCELLED')),
            last_event_at timestamptz NOT NULL,
            updated_at    timestamptz NOT NULL
        )"""
    )
    op.execute("ALTER TABLE zone_inventory ADD COLUMN capacity_event_at timestamptz")
    op.execute("CREATE INDEX ix_orders_user_created ON orders (user_id, created_at DESC, order_id DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_orders_user_created")
    op.execute("ALTER TABLE zone_inventory DROP COLUMN IF EXISTS capacity_event_at")
    op.execute("DROP TABLE IF EXISTS event_sale")

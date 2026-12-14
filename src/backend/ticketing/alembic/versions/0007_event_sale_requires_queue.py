"""`event_sale.requires_queue` y su línea de tiempo (sala de espera virtual, ADR 003).

- `requires_queue`: el evento exige un token de admisión para crear holds (por defecto `false`).
- `queue_event_at`: `occurred_at` del último cambio del flag aplicado. Es independiente de `last_event_at` (estado de
  venta) para que un `updated` no vuelva obsoletos a un `published` o `cancelled` que llegue después.
Es expand-only: sin el flag, el comportamiento de holds no cambia.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE event_sale ADD COLUMN requires_queue boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE event_sale ADD COLUMN queue_event_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE event_sale DROP COLUMN IF EXISTS queue_event_at")
    op.execute("ALTER TABLE event_sale DROP COLUMN IF EXISTS requires_queue")

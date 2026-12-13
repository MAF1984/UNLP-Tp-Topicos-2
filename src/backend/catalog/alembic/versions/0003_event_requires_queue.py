"""Flag `requires_queue` de catalog.events para la sala de espera virtual (ADR 003, expand-only).

Por defecto `false`: los eventos existentes y los que no lo indiquen se comportan como hasta ahora.

Revision ID: 0003_event_requires_queue
Revises: 0002_outbox_relay_columns
Create Date: 2026-12-13

Nota: encadena a 0002 porque esta rama sale de Development sin la migración del change 10 (0003_event_search). Al
mergear ambos changes, el segundo en llegar debe cambiar su `down_revision` para dejar una sola cabeza.
"""

from alembic import op

revision = "0003_event_requires_queue"
down_revision = "0002_outbox_relay_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE catalog.events ADD COLUMN requires_queue boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE catalog.events DROP COLUMN IF EXISTS requires_queue")

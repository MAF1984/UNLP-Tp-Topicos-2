"""Flag `requires_queue` de catalog.events para la sala de espera virtual (ADR 003, expand-only).

Por defecto `false`: los eventos existentes y los que no lo indiquen se comportan como hasta ahora.

Revision ID: 0003_event_requires_queue
Revises: 0003_event_search
Create Date: 2026-12-13

Nota: encadena a 0003_event_search (change 10, ya en Development) para que Catalog tenga una sola cabeza de Alembic.
"""

from alembic import op

revision = "0003_event_requires_queue"
down_revision = "0003_event_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE catalog.events ADD COLUMN requires_queue boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE catalog.events DROP COLUMN IF EXISTS requires_queue")

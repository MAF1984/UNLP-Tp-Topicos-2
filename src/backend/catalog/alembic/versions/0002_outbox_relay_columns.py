"""Columnas del relay en catalog.outbox: seq, trace_id, attempts, last_error (design D4, expand-only).

Las filas sin publicar anteriores a esta migración llevan el payload viejo (sin el contrato v1 enriquecido) y
Ticketing nunca las recibió; se marcan como publicadas con `last_error = 'pre-relay'` para que el relay no las envíe.

Revision ID: 0002_outbox_relay_columns
Revises: 0001_initial_catalog
Create Date: 2026-12-12
"""

from alembic import op

revision = "0002_outbox_relay_columns"
down_revision = "0001_initial_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE catalog.outbox ADD COLUMN seq bigint GENERATED ALWAYS AS IDENTITY")
    op.execute("ALTER TABLE catalog.outbox ADD COLUMN trace_id text")
    op.execute("ALTER TABLE catalog.outbox ADD COLUMN attempts integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE catalog.outbox ADD COLUMN last_error text")
    op.execute(
        "UPDATE catalog.outbox SET published_at = now(), last_error = 'pre-relay' WHERE published_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_catalog_outbox_unpublished ON catalog.outbox (seq) WHERE published_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS catalog.ix_catalog_outbox_unpublished")
    op.execute("ALTER TABLE catalog.outbox DROP COLUMN last_error")
    op.execute("ALTER TABLE catalog.outbox DROP COLUMN attempts")
    op.execute("ALTER TABLE catalog.outbox DROP COLUMN trace_id")
    op.execute("ALTER TABLE catalog.outbox DROP COLUMN seq")

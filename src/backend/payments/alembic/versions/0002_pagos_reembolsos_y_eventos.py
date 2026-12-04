"""Esquema payments (D11): pagos, reembolsos, confirmaciones de la pasarela, Outbox e inbox.

Ninguna tabla guarda PAN ni CVV (ADR 009). Los instantes los provee el puerto Clock (ningún DEFAULT usa now()).
`refund.payment_id` no tiene FK a propósito: un reembolso de un pago inexistente debe poder registrarse
(PAYMENT_NOT_FOUND) para deduplicar por `refund_id`.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-23
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = [
    """CREATE TABLE payment (
        payment_id      uuid PRIMARY KEY,
        order_id        uuid NOT NULL,
        amount_minor    bigint NOT NULL CHECK (amount_minor > 0),
        currency        char(3) NOT NULL,
        status          text NOT NULL CHECK (status IN ('PENDING', 'SUCCEEDED', 'FAILED', 'UNKNOWN', 'REFUNDED')),
        idempotency_key text NOT NULL UNIQUE,
        request_hash    text NOT NULL,
        gateway_ref     text,
        version         integer NOT NULL DEFAULT 1,
        created_at      timestamptz NOT NULL
    )""",
    "CREATE INDEX ix_payment_unknown ON payment (created_at) WHERE status = 'UNKNOWN'",
    """CREATE TABLE refund (
        refund_id  uuid PRIMARY KEY,
        payment_id uuid NOT NULL,
        status     text NOT NULL CHECK (status IN ('REQUESTED', 'COMPLETED', 'FAILED')),
        reason     text,
        created_at timestamptz NOT NULL
    )""",
    """CREATE TABLE webhook_event (
        event_id    text PRIMARY KEY,
        received_at timestamptz NOT NULL
    )""",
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
    )""",
    "CREATE INDEX ix_outbox_pending ON outbox (seq) WHERE published_at IS NULL",
    """CREATE TABLE inbox (
        message_id  text NOT NULL,
        consumer    text NOT NULL,
        received_at timestamptz NOT NULL,
        PRIMARY KEY (message_id, consumer)
    )""",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in ("inbox", "outbox", "webhook_event", "refund", "payment"):
        op.execute(f"DROP TABLE IF EXISTS {table}")

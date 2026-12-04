import uuid
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from payments_app.application.ports import Clock, PaymentRepository, RefundRepository, WebhookEventRepository
from payments_app.domain.errors import StaleVersion
from payments_app.domain.money import Money
from payments_app.domain.payment import Payment, PaymentStatus
from payments_app.domain.refund import Refund, RefundStatus


def _payment(row) -> Payment:
    return Payment(
        payment_id=row.payment_id, order_id=row.order_id, amount=Money(int(row.amount_minor), row.currency.strip()),
        idempotency_key=row.idempotency_key, request_hash=row.request_hash, status=PaymentStatus(row.status),
        gateway_ref=row.gateway_ref, version=row.version,
    )


class PostgresPaymentRepository(PaymentRepository):
    """Pagos con lock optimista por `version` y mapeo manual fila <-> dominio (SQLAlchemy Core, sin ORM)."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def add_if_absent(self, payment: Payment) -> bool:
        inserted = await self._conn.execute(
            text(
                "INSERT INTO payment (payment_id, order_id, amount_minor, currency, status, idempotency_key, request_hash, "
                "gateway_ref, version, created_at) VALUES (:id, :o, :a, :c, :s, :k, :h, :g, :v, :now) "
                "ON CONFLICT (idempotency_key) DO NOTHING RETURNING 1"
            ),
            {"id": payment.payment_id, "o": payment.order_id, "a": payment.amount.amount_minor,
             "c": payment.amount.currency, "s": payment.status.value, "k": payment.idempotency_key,
             "h": payment.request_hash, "g": payment.gateway_ref, "v": payment.version, "now": self._clock.now()},
        )
        return inserted.first() is not None

    async def get(self, payment_id: uuid.UUID) -> Payment | None:
        row = (await self._conn.execute(text("SELECT * FROM payment WHERE payment_id = :id"), {"id": payment_id})).first()
        return _payment(row) if row else None

    async def get_by_key(self, idempotency_key: str) -> Payment | None:
        row = (
            await self._conn.execute(text("SELECT * FROM payment WHERE idempotency_key = :k"), {"k": idempotency_key})
        ).first()
        return _payment(row) if row else None

    async def save(self, payment: Payment, expected_version: int) -> None:
        result = await self._conn.execute(
            text(
                "UPDATE payment SET status = :s, gateway_ref = :g, version = :v "
                "WHERE payment_id = :id AND version = :expected"
            ),
            {"s": payment.status.value, "g": payment.gateway_ref, "v": payment.version, "id": payment.payment_id,
             "expected": expected_version},
        )
        if result.rowcount != 1:
            raise StaleVersion()

    async def list_unknown(self, limit: int) -> list[Payment]:
        rows = await self._conn.execute(
            text("SELECT * FROM payment WHERE status = 'UNKNOWN' ORDER BY created_at LIMIT :n"), {"n": limit}
        )
        return [_payment(r) for r in rows.all()]


def _refund(row) -> Refund:
    return Refund(
        row.refund_id, row.payment_id, RefundStatus(row.status), row.reason, row.attempts, row.next_attempt_at
    )


class PostgresRefundRepository(RefundRepository):
    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def add(self, refund: Refund) -> bool:
        inserted = await self._conn.execute(
            text(
                "INSERT INTO refund (refund_id, payment_id, status, reason, attempts, next_attempt_at, created_at) "
                "VALUES (:r, :p, :s, :why, :a, :n, :now) ON CONFLICT DO NOTHING RETURNING 1"
            ),
            {"r": refund.refund_id, "p": refund.payment_id, "s": refund.status.value, "why": refund.reason,
             "a": refund.attempts, "n": refund.next_attempt_at, "now": self._clock.now()},
        )
        return inserted.first() is not None

    async def get(self, refund_id: uuid.UUID, for_update: bool = False) -> Refund | None:
        lock = " FOR UPDATE" if for_update else ""
        row = (await self._conn.execute(text(f"SELECT * FROM refund WHERE refund_id = :r{lock}"), {"r": refund_id})).first()
        return _refund(row) if row else None

    async def list_due(self, now: datetime, grace: timedelta, limit: int) -> list[Refund]:
        rows = await self._conn.execute(
            text(
                "SELECT * FROM refund WHERE status = 'PENDING' AND COALESCE(next_attempt_at, created_at + :grace) <= :now "
                "ORDER BY COALESCE(next_attempt_at, created_at + :grace) LIMIT :n"
            ),
            {"now": now, "grace": grace, "n": limit},
        )
        return [_refund(r) for r in rows.all()]

    async def save(self, refund: Refund) -> None:
        await self._conn.execute(
            text(
                "UPDATE refund SET status = :s, reason = :why, attempts = :a, next_attempt_at = :n WHERE refund_id = :r"
            ),
            {"s": refund.status.value, "why": refund.reason, "a": refund.attempts, "n": refund.next_attempt_at,
             "r": refund.refund_id},
        )


class PostgresWebhookEventRepository(WebhookEventRepository):
    def __init__(self, conn: AsyncConnection):
        self._conn = conn

    async def register(self, event_id: str, now: datetime) -> bool:
        inserted = await self._conn.execute(
            text("INSERT INTO webhook_event (event_id, received_at) VALUES (:e, :now) ON CONFLICT (event_id) DO NOTHING RETURNING 1"),
            {"e": event_id, "now": now},
        )
        return inserted.first() is not None

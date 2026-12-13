import uuid
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.ports import (
    Clock,
    OrderRepository,
    OrderSummary,
    RefundRepository,
    TicketRepository,
)
from ticketing_app.domain.errors import StaleVersion
from ticketing_app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from ticketing_app.domain.money import Money
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.payment_retry import MAX_ATTEMPTS
from ticketing_app.domain.refund import (
    Refund,
    RefundAuditAction,
    RefundAuditEntry,
    RefundKind,
    RefundStatus,
)
from ticketing_app.domain.ticket import Ticket


def _order(row) -> Order:
    return Order(
        order_id=OrderId(row.order_id), hold_id=HoldId(row.hold_id), user_id=UserId(row.user_id),
        total=Money(int(row.total_minor), row.currency.strip()), status=OrderStatus(row.status),
        payment_id=row.payment_id, payment_attempts=row.payment_attempts, version=row.version,
        failure_reason=row.failure_reason, failure_detail=row.failure_detail,
        next_payment_attempt_at=row.next_payment_attempt_at,
    )


class PostgresOrderRepository(OrderRepository):
    """Órdenes con lock optimista por `version` y mapeo manual fila <-> dominio (SQLAlchemy Core, sin ORM)."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def add(self, order: Order) -> None:
        await self._conn.execute(
            text(
                "INSERT INTO orders (order_id, hold_id, user_id, status, total_minor, currency, payment_id, payment_attempts, "
                "next_payment_attempt_at, failure_reason, failure_detail, version, created_at) "
                "VALUES (:id, :h, :u, :s, :t, :c, :p, :a, :n, :fr, :fd, :v, :now)"
            ),
            {"id": order.order_id.value, "h": order.hold_id.value, "u": order.user_id.value, "s": order.status.value,
             "t": order.total.amount_minor, "c": order.total.currency, "p": order.payment_id, "a": order.payment_attempts,
             "n": order.next_payment_attempt_at, "fr": order.failure_reason, "fd": order.failure_detail,
             "v": order.version, "now": self._clock.now()},
        )

    async def list_by_user(
        self, user_id: UserId, status: OrderStatus | None, page: int, page_size: int
    ) -> tuple[list[OrderSummary], int]:
        params = {"u": user_id.value, "s": status.value if status else None}
        where = "o.user_id = :u AND (CAST(:s AS text) IS NULL OR o.status = CAST(:s AS text))"
        total = await self._conn.scalar(text(f"SELECT count(*) FROM orders o WHERE {where}"), params)
        rows = await self._conn.execute(
            text(
                "SELECT o.order_id, o.hold_id, h.event_id, o.status, o.total_minor, o.currency, o.created_at, o.version "
                f"FROM orders o JOIN hold h ON h.hold_id = o.hold_id WHERE {where} "
                "ORDER BY o.created_at DESC, o.order_id DESC LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": page_size, "offset": (page - 1) * page_size},
        )
        items = [
            OrderSummary(OrderId(r.order_id), r.hold_id, r.event_id, OrderStatus(r.status), int(r.total_minor),
                         r.currency.strip(), r.created_at, r.version)
            for r in rows
        ]
        return items, int(total)

    async def get(self, order_id: OrderId) -> Order | None:
        row = (await self._conn.execute(text("SELECT * FROM orders WHERE order_id = :id"), {"id": order_id.value})).first()
        return _order(row) if row else None

    async def get_by_hold(self, hold_id: HoldId) -> Order | None:
        row = (await self._conn.execute(text("SELECT * FROM orders WHERE hold_id = :h"), {"h": hold_id.value})).first()
        return _order(row) if row else None

    async def save(self, order: Order, expected_version: int) -> None:
        result = await self._conn.execute(
            text(
                "UPDATE orders SET status = :s, payment_id = :p, failure_reason = :fr, failure_detail = :fd, version = :v, "
                "next_payment_attempt_at = CASE WHEN CAST(:s AS text) <> 'PENDING_PAYMENT' OR CAST(:p AS text) IS NOT NULL "
                "THEN NULL ELSE next_payment_attempt_at END WHERE order_id = :id AND version = :expected"
            ),
            {"s": order.status.value, "p": order.payment_id, "fr": order.failure_reason, "fd": order.failure_detail,
             "v": order.version, "id": order.order_id.value, "expected": expected_version},
        )
        if result.rowcount != 1:
            raise StaleVersion()

    async def claim_payment_retries(self, now: datetime, lease: timedelta, limit: int) -> list[Order]:
        rows = await self._conn.execute(
            text(
                "WITH due AS (SELECT o.order_id FROM orders o JOIN hold h ON h.hold_id = o.hold_id "
                "WHERE o.status = 'PENDING_PAYMENT' AND o.payment_id IS NULL AND o.payment_attempts < :max "
                "AND o.next_payment_attempt_at <= :now AND h.status = 'HELD' AND h.held_until > :now "
                "ORDER BY o.next_payment_attempt_at LIMIT :n FOR UPDATE OF o SKIP LOCKED) "
                "UPDATE orders SET payment_attempts = payment_attempts + 1, next_payment_attempt_at = :until "
                "WHERE order_id IN (SELECT order_id FROM due) RETURNING *"
            ),
            {"max": MAX_ATTEMPTS, "now": now, "n": limit, "until": now + lease},
        )
        return sorted((_order(r) for r in rows.all()), key=lambda o: str(o.order_id))

    async def defer_payment_retries(self, now: datetime, until: datetime) -> int:
        result = await self._conn.execute(
            text(
                "UPDATE orders SET next_payment_attempt_at = :until WHERE status = 'PENDING_PAYMENT' AND payment_id IS NULL "
                "AND payment_attempts < :max AND next_payment_attempt_at <= :now"
            ),
            {"until": until, "max": MAX_ATTEMPTS, "now": now},
        )
        return result.rowcount

    async def schedule_payment_retry(self, order_id: OrderId, at: datetime | None) -> None:
        await self._conn.execute(
            text(
                "UPDATE orders SET next_payment_attempt_at = :at "
                "WHERE order_id = :id AND status = 'PENDING_PAYMENT' AND payment_id IS NULL"
            ),
            {"at": at, "id": order_id.value},
        )

    async def release_payment_attempt(self, order_id: OrderId, until: datetime) -> None:
        await self._conn.execute(
            text(
                "UPDATE orders SET payment_attempts = GREATEST(payment_attempts - 1, 0), next_payment_attempt_at = :until "
                "WHERE order_id = :id AND status = 'PENDING_PAYMENT' AND payment_id IS NULL"
            ),
            {"until": until, "id": order_id.value},
        )

    async def list_paid_by_event_batch(
        self, event_id: uuid.UUID, *, after_order_id: uuid.UUID | None, limit: int
    ) -> list[Order]:
        rows = await self._conn.execute(
            text(
                "SELECT o.* FROM orders o JOIN hold h ON h.hold_id = o.hold_id "
                "WHERE h.event_id = :e AND o.status = 'PAID' "
                "AND (CAST(:after AS uuid) IS NULL OR o.order_id > CAST(:after AS uuid)) "
                "ORDER BY o.order_id ASC LIMIT :limit"
            ),
            {"e": event_id, "after": after_order_id, "limit": limit},
        )
        return [_order(r) for r in rows.all()]


class PostgresTicketRepository(TicketRepository):
    def __init__(self, conn: AsyncConnection):
        self._conn = conn

    async def add_many(self, tickets: list[Ticket]) -> None:
        for ticket in tickets:
            await self._conn.execute(
                text("INSERT INTO ticket (ticket_id, order_id, seat_id, zone_id, status) VALUES (:t, :o, :s, :z, :st)"),
                {"t": ticket.ticket_id, "o": ticket.order_id.value, "s": ticket.seat_id.value if ticket.seat_id else None,
                 "z": ticket.zone_id.value if ticket.zone_id else None, "st": str(ticket.status)},
            )

    async def list_by_order(self, order_id: OrderId) -> list[Ticket]:
        rows = await self._conn.execute(
            text("SELECT * FROM ticket WHERE order_id = :o ORDER BY ticket_id"), {"o": order_id.value}
        )
        return [
            Ticket(order_id=order_id, seat_id=SeatId(r.seat_id) if r.seat_id else None,
                   zone_id=ZoneId(r.zone_id) if r.zone_id else None, ticket_id=r.ticket_id, status=r.status)
            for r in rows.all()
        ]

    async def set_status_by_order(self, order_id: OrderId, status: str) -> None:
        await self._conn.execute(
            text("UPDATE ticket SET status = :st WHERE order_id = :o"),
            {"st": str(status), "o": order_id.value},
        )


def _refund(row) -> Refund:
    return Refund(
        refund_id=row.refund_id,
        order_id=OrderId(row.order_id),
        payment_id=row.payment_id,
        status=RefundStatus(row.status),
        reason=row.reason or "",
        kind=RefundKind(row.kind),
        user_id=UserId(row.user_id) if row.user_id is not None else None,
        event_id=row.event_id,
        version=int(row.version),
        created_at=row.created_at,
        decided_by=UserId(row.decided_by) if row.decided_by is not None else None,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
    )


def _audit(row) -> RefundAuditEntry:
    return RefundAuditEntry(
        audit_id=row.audit_id,
        refund_id=row.refund_id,
        order_id=OrderId(row.order_id),
        actor_id=UserId(row.actor_id) if row.actor_id is not None else None,
        actor_role=row.actor_role,
        action=RefundAuditAction(row.action),
        note=row.note,
        created_at=row.created_at,
    )


class PostgresRefundRepository(RefundRepository):
    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def add(self, refund: Refund) -> bool:
        try:
            async with self._conn.begin_nested():
                inserted = await self._conn.execute(
                    text(
                        "INSERT INTO refund (refund_id, order_id, payment_id, status, kind, user_id, event_id, "
                        "reason, decided_by, decided_at, decision_note, version, created_at) "
                        "VALUES (:r, :o, :p, :s, :k, :u, :e, :why, :db, :da, :dn, :v, :now) "
                        "ON CONFLICT (refund_id) DO NOTHING RETURNING 1"
                    ),
                    {
                        "r": refund.refund_id,
                        "o": refund.order_id.value,
                        "p": refund.payment_id,
                        "s": refund.status.value,
                        "k": refund.kind.value,
                        "u": refund.user_id.value if refund.user_id is not None else None,
                        "e": refund.event_id,
                        "why": refund.reason,
                        "db": refund.decided_by.value if refund.decided_by is not None else None,
                        "da": refund.decided_at,
                        "dn": refund.decision_note,
                        "v": refund.version,
                        "now": refund.created_at or self._clock.now(),
                    },
                )
                return inserted.first() is not None
        except IntegrityError as error:
            if "uq_refund_active_order" in str(error.orig):
                return False
            raise

    async def get(self, refund_id: uuid.UUID) -> Refund | None:
        row = (await self._conn.execute(text("SELECT * FROM refund WHERE refund_id = :r"), {"r": refund_id})).first()
        return _refund(row) if row is not None else None

    async def get_active_by_order(self, order_id: OrderId) -> Refund | None:
        row = (
            await self._conn.execute(
                text(
                    "SELECT * FROM refund WHERE order_id = :o "
                    "AND status IN ('REQUESTED', 'REFUND_IN_PROGRESS') LIMIT 1"
                ),
                {"o": order_id.value},
            )
        ).first()
        return _refund(row) if row is not None else None

    async def list_refunds(
        self,
        *,
        user_id: UserId | None,
        status: RefundStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Refund], int]:
        params = {
            "u": user_id.value if user_id is not None else None,
            "s": status.value if status is not None else None,
        }
        where = (
            "(CAST(:u AS uuid) IS NULL OR user_id = CAST(:u AS uuid)) "
            "AND (CAST(:s AS text) IS NULL OR status = CAST(:s AS text))"
        )
        total = await self._conn.scalar(text(f"SELECT count(*) FROM refund WHERE {where}"), params)
        rows = await self._conn.execute(
            text(
                f"SELECT * FROM refund WHERE {where} "
                "ORDER BY created_at DESC, refund_id DESC LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": page_size, "offset": (page - 1) * page_size},
        )
        return [_refund(r) for r in rows.all()], int(total)

    async def save(self, refund: Refund, expected_version: int | None = None) -> None:
        params = {
            "s": refund.status.value,
            "k": refund.kind.value,
            "why": refund.reason,
            "db": refund.decided_by.value if refund.decided_by is not None else None,
            "da": refund.decided_at,
            "dn": refund.decision_note,
            "v": refund.version,
            "r": refund.refund_id,
        }
        if expected_version is not None:
            result = await self._conn.execute(
                text(
                    "UPDATE refund SET status = :s, kind = :k, reason = :why, decided_by = :db, "
                    "decided_at = :da, decision_note = :dn, version = :v "
                    "WHERE refund_id = :r AND version = :expected"
                ),
                {**params, "expected": expected_version},
            )
        else:
            result = await self._conn.execute(
                text(
                    "UPDATE refund SET status = :s, kind = :k, reason = :why, decided_by = :db, "
                    "decided_at = :da, decision_note = :dn, version = :v WHERE refund_id = :r"
                ),
                params,
            )
        if result.rowcount != 1:
            raise StaleVersion()

    async def add_audit(self, entry: RefundAuditEntry) -> None:
        await self._conn.execute(
            text(
                "INSERT INTO refund_audit_log (audit_id, refund_id, order_id, actor_id, actor_role, "
                "action, note, created_at) VALUES (:id, :r, :o, :aid, :role, :act, :note, :now)"
            ),
            {
                "id": entry.audit_id,
                "r": entry.refund_id,
                "o": entry.order_id.value,
                "aid": entry.actor_id.value if entry.actor_id is not None else None,
                "role": entry.actor_role,
                "act": entry.action.value,
                "note": entry.note,
                "now": entry.created_at,
            },
        )

    async def list_audit(self, refund_id: uuid.UUID) -> list[RefundAuditEntry]:
        rows = await self._conn.execute(
            text("SELECT * FROM refund_audit_log WHERE refund_id = :r ORDER BY created_at ASC, audit_id ASC"),
            {"r": refund_id},
        )
        return [_audit(r) for r in rows.all()]

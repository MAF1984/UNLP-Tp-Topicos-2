"""Fakes en memoria de los puertos de Payments para tests de aplicación (con rollback transaccional)."""

import asyncio
import copy
import uuid
from dataclasses import replace
from datetime import datetime, timedelta

from payments_app.application.event_naming import event_version
from payments_app.application.ports import (
    Clock,
    EventPublisher,
    InboxGuard,
    Outbox,
    OutboxMessage,
    PaymentRepository,
    RefundRepository,
    UnitOfWork,
    WebhookEventRepository,
)
from payments_app.domain.errors import StaleVersion
from payments_app.domain.payment import Payment, PaymentStatus
from payments_app.domain.refund import Refund, RefundStatus
from payments_app.infrastructure.tracing import trace_id_var
from tests.shared.fakes import FakeClock as BaseFakeClock

_STATE = ("payments", "refunds", "refund_created", "webhooks", "outbox", "outbox_messages", "inbox")


class FakeClock(BaseFakeClock, Clock):
    """Reloj controlable que además cumple el puerto Clock de payments."""


class InMemoryDb:
    def __init__(self):
        self.payments: dict[uuid.UUID, Payment] = {}
        self.refunds: dict[uuid.UUID, Refund] = {}
        self.refund_created: dict[uuid.UUID, datetime] = {}
        self.webhooks: set[str] = set()
        self.outbox: list[tuple[str, str, dict]] = []  # (tipo, aggregate_id, payload) en orden de alta
        self.outbox_messages: dict[str, dict] = {}
        self.inbox: set[tuple[str, str]] = set()
        self.transactions_open = 0

    def snapshot(self) -> dict:
        return {name: copy.deepcopy(getattr(self, name)) for name in _STATE}

    def restore(self, snap: dict) -> None:
        for name, value in snap.items():
            setattr(self, name, value)

    def events(self, event_type: str) -> list[dict]:
        return [payload for kind, _, payload in self.outbox if kind == event_type]


class FakePaymentRepository(PaymentRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add_if_absent(self, payment: Payment) -> bool:
        if any(p.idempotency_key == payment.idempotency_key for p in self._db.payments.values()):
            return False
        self._db.payments[payment.payment_id] = copy.deepcopy(payment)
        return True

    async def get(self, payment_id: uuid.UUID) -> Payment | None:
        payment = self._db.payments.get(payment_id)
        return copy.deepcopy(payment) if payment else None

    async def get_by_key(self, idempotency_key: str) -> Payment | None:
        for payment in self._db.payments.values():
            if payment.idempotency_key == idempotency_key:
                return copy.deepcopy(payment)
        return None

    async def save(self, payment: Payment, expected_version: int) -> None:
        stored = self._db.payments.get(payment.payment_id)
        if stored is None or stored.version != expected_version:
            raise StaleVersion()
        self._db.payments[payment.payment_id] = copy.deepcopy(payment)

    async def list_unknown(self, limit: int) -> list[Payment]:
        unknown = [p for p in self._db.payments.values() if p.status == PaymentStatus.UNKNOWN]
        return [copy.deepcopy(p) for p in unknown[:limit]]


class FakeRefundRepository(RefundRepository):
    def __init__(self, db: InMemoryDb, clock):
        self._db = db
        self._clock = clock

    async def add(self, refund: Refund) -> bool:
        if refund.refund_id in self._db.refunds:
            return False
        if refund.status != RefundStatus.FAILED and any(
            r.payment_id == refund.payment_id and r.status != RefundStatus.FAILED for r in self._db.refunds.values()
        ):
            return False  # índice único parcial: un solo refund no FAILED por pago
        self._db.refunds[refund.refund_id] = refund
        self._db.refund_created[refund.refund_id] = self._clock.now()
        return True

    async def get(self, refund_id: uuid.UUID, for_update: bool = False) -> Refund | None:
        return self._db.refunds.get(refund_id)

    async def list_due(self, now: datetime, grace: timedelta, limit: int) -> list[Refund]:
        def due_at(refund: Refund) -> datetime:
            return refund.next_attempt_at or self._db.refund_created[refund.refund_id] + grace

        due = [r for r in self._db.refunds.values() if r.status == RefundStatus.PENDING and due_at(r) <= now]
        return sorted(due, key=due_at)[:limit]

    async def save(self, refund: Refund) -> None:
        self._db.refunds[refund.refund_id] = refund


class FakeWebhookEventRepository(WebhookEventRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def register(self, event_id: str, now: datetime) -> bool:
        if event_id in self._db.webhooks:
            return False
        self._db.webhooks.add(event_id)
        return True


class FakeOutbox(Outbox):
    def __init__(self, db: InMemoryDb, clock):
        self._db = db
        self._clock = clock

    async def add(self, event_type: str, aggregate_id: str, payload: dict) -> None:
        message = OutboxMessage(
            message_id=str(uuid.uuid4()), type=event_type, version=event_version(event_type), aggregate_id=aggregate_id,
            occurred_at=self._clock.now(), trace_id=trace_id_var.get() or str(uuid.uuid4()),
            payload=copy.deepcopy(payload),
        )
        self._db.outbox.append((event_type, aggregate_id, copy.deepcopy(payload)))
        self._db.outbox_messages[message.message_id] = {"message": message, "published_at": None, "last_error": None}

    async def claim_pending(self, limit: int) -> list[OutboxMessage]:
        pending = [r for r in self._db.outbox_messages.values() if r["published_at"] is None]
        return [replace(r["message"], attempts=r.get("attempts", 0)) for r in pending[:limit]]

    async def mark_published(self, message_id: str, now: datetime) -> None:
        self._db.outbox_messages[message_id]["published_at"] = now

    async def record_failure(self, message_id: str, error: str) -> None:
        row = self._db.outbox_messages[message_id]
        row["attempts"] = row.get("attempts", 0) + 1
        row["last_error"] = error


class FakeInboxGuard(InboxGuard):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def first_time(self, message_id: str, consumer: str) -> bool:
        if (message_id, consumer) in self._db.inbox:
            return False
        self._db.inbox.add((message_id, consumer))
        return True


class FakeUnitOfWork(UnitOfWork):
    def __init__(self, db: InMemoryDb, clock=None):
        self._db = db
        self._snapshot: dict | None = None
        clock = clock or FakeClock()
        self.payments = FakePaymentRepository(db)
        self.refunds = FakeRefundRepository(db, clock)
        self.webhooks = FakeWebhookEventRepository(db)
        self.outbox = FakeOutbox(db, clock)
        self.inbox = FakeInboxGuard(db)

    async def __aenter__(self) -> "FakeUnitOfWork":
        self._snapshot = self._db.snapshot()
        self._db.transactions_open += 1
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            await super().__aexit__(exc_type, exc, tb)
        finally:
            self._db.transactions_open -= 1

    async def commit(self) -> None:
        self._snapshot = None

    async def rollback(self) -> None:
        if self._snapshot is not None:
            self._db.restore(self._snapshot)
            self._snapshot = None


class FakeEventPublisher(EventPublisher):
    def __init__(self, fail_times: int = 0, delay: float = 0.0):
        self.published: list[OutboxMessage] = []
        self._fail_times, self._delay = fail_times, delay

    async def publish(self, message: OutboxMessage) -> None:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError("broker caído")
        self.published.append(message)

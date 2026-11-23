"""Fakes en memoria de los puertos de Ticketing (tarea 4.2) para tests de aplicación.

`InMemoryDb` es el "estado persistido"; `FakeUnitOfWork` toma una instantánea al abrir y la restaura si el
bloque falla, de modo que el rollback también revierte el inventario.
"""

import copy
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.application.ports import (
    HoldRepository,
    IdempotencyDecision,
    IdempotencyOutcome,
    IdempotencyRequest,
    IdempotencyStore,
    InboxGuard,
    OrderRepository,
    Outbox,
    PaymentsClient,
    PriceQuote,
    RefundRepository,
    SeatInventory,
    UnitOfWork,
    ZoneInventory,
)
from app.domain.errors import (
    PaymentsUnavailable,
    SeatNotFound,
    SeatUnavailable,
    StaleVersion,
    ZoneNotFound,
    ZoneSoldOut,
)
from app.domain.hold import Hold, HoldStatus
from app.domain.ids import HoldId, OrderId, SeatId, ZoneId
from app.domain.order import Order
from app.domain.refund import Refund

IDEMPOTENCY_LOCK = timedelta(seconds=30)
IDEMPOTENCY_RETENTION = timedelta(hours=24)
_STATE = (
    "holds", "orders", "refunds", "idempotency", "outbox", "inbox", "seat_known", "seat_active", "zone_capacity",
    "zone_available", "zone_price",
)


@dataclass
class SeatAllocation:
    hold_id: HoldId
    held_until: datetime


class InMemoryDb:
    def __init__(self, currency: str = "ARS"):
        self.currency = currency
        self.holds: dict[HoldId, Hold] = {}
        self.orders: dict[OrderId, Order] = {}
        self.refunds: dict[uuid.UUID, Refund] = {}
        self.idempotency: dict[tuple, dict] = {}
        self.outbox: list[tuple[str, str, dict]] = []
        self.inbox: set[tuple[str, str]] = set()
        self.seat_known: dict[tuple[uuid.UUID, SeatId], int] = {}  # (evento, asiento) -> precio
        self.seat_active: dict[tuple[uuid.UUID, SeatId], SeatAllocation] = {}
        self.zone_capacity: dict[ZoneId, int] = {}
        self.zone_available: dict[ZoneId, int] = {}
        self.zone_price: dict[ZoneId, int] = {}
        self.transactions_open = 0

    def add_seat(self, event_id: uuid.UUID, seat_id: SeatId, price_minor: int) -> None:
        self.seat_known[(event_id, seat_id)] = price_minor

    def add_zone(self, zone_id: ZoneId, capacity: int, price_minor: int) -> None:
        self.zone_capacity[zone_id] = capacity
        self.zone_available[zone_id] = capacity
        self.zone_price[zone_id] = price_minor

    def snapshot(self) -> dict:
        return {name: copy.deepcopy(getattr(self, name)) for name in _STATE}

    def restore(self, snap: dict) -> None:
        for name, value in snap.items():
            setattr(self, name, value)


# ------------------------------------------------------------------ repositorios
class FakeHoldRepository(HoldRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add(self, hold: Hold) -> None:
        self._db.holds[hold.hold_id] = copy.deepcopy(hold)

    async def get(self, hold_id: HoldId) -> Hold | None:
        hold = self._db.holds.get(hold_id)
        return copy.deepcopy(hold) if hold else None

    async def save(self, hold: Hold, expected_version: int) -> None:
        stored = self._db.holds.get(hold.hold_id)
        if stored is None or stored.version != expected_version:
            raise StaleVersion()
        self._db.holds[hold.hold_id] = copy.deepcopy(hold)

    async def list_due(self, now: datetime, limit: int) -> list[Hold]:
        due = [h for h in self._db.holds.values() if h.status == HoldStatus.HELD and h.is_expired(now)]
        due.sort(key=lambda h: h.held_until)
        return [copy.deepcopy(h) for h in due[:limit]]


class FakeOrderRepository(OrderRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add(self, order: Order) -> None:
        self._db.orders[order.order_id] = copy.deepcopy(order)

    async def get(self, order_id: OrderId) -> Order | None:
        order = self._db.orders.get(order_id)
        return copy.deepcopy(order) if order else None

    async def get_by_hold(self, hold_id: HoldId) -> Order | None:
        for order in self._db.orders.values():
            if order.hold_id == hold_id:
                return copy.deepcopy(order)
        return None

    async def save(self, order: Order, expected_version: int) -> None:
        stored = self._db.orders.get(order.order_id)
        if stored is None or stored.version != expected_version:
            raise StaleVersion()
        self._db.orders[order.order_id] = copy.deepcopy(order)


class FakeRefundRepository(RefundRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add(self, refund: Refund) -> bool:
        if refund.refund_id in self._db.refunds:
            return False
        self._db.refunds[refund.refund_id] = refund
        return True

    async def get(self, refund_id: uuid.UUID) -> Refund | None:
        return self._db.refunds.get(refund_id)


# ------------------------------------------------------------------ idempotencia, outbox, inbox
class FakeIdempotencyStore(IdempotencyStore):
    def __init__(self, db: InMemoryDb):
        self._db = db

    @staticmethod
    def _pk(r: IdempotencyRequest) -> tuple:
        return (r.user_id, r.method, r.route, r.key)

    async def begin(self, request: IdempotencyRequest, now: datetime) -> IdempotencyDecision:
        pk, started = self._pk(request), IdempotencyDecision(IdempotencyOutcome.STARTED)
        row = self._db.idempotency.get(pk)
        if row is None or now >= row["created_at"] + IDEMPOTENCY_RETENTION:  # inexistente o retención vencida
            self._db.idempotency[pk] = self._new_row(request, now)
            return started
        if row["request_hash"] != request.request_hash:
            return IdempotencyDecision(IdempotencyOutcome.REUSED)
        if row["status"] == "COMPLETED":
            return IdempotencyDecision(
                IdempotencyOutcome.REPLAY, response_status=row["response_status"], response_body=row["response_body"]
            )
        if row["locked_until"] > now:
            remaining = max(1, math.ceil((row["locked_until"] - now).total_seconds()))
            return IdempotencyDecision(IdempotencyOutcome.IN_PROGRESS, retry_after=remaining)
        row["locked_until"] = now + IDEMPOTENCY_LOCK  # lock vencido: se retoma
        return started

    @staticmethod
    def _new_row(request: IdempotencyRequest, now: datetime) -> dict:
        return {
            "request_hash": request.request_hash, "status": "IN_PROGRESS", "locked_until": now + IDEMPOTENCY_LOCK,
            "created_at": now, "response_status": None, "response_body": None,
        }

    async def complete(self, request: IdempotencyRequest, response_status: int, response_body: dict, now: datetime) -> None:
        row = self._db.idempotency[self._pk(request)]
        row.update(status="COMPLETED", response_status=response_status, response_body=copy.deepcopy(response_body))

    async def release(self, request: IdempotencyRequest) -> None:
        self._db.idempotency.pop(self._pk(request), None)

    async def purge_expired(self, now: datetime) -> int:
        old = [pk for pk, row in self._db.idempotency.items() if now >= row["created_at"] + IDEMPOTENCY_RETENTION]
        for pk in old:
            del self._db.idempotency[pk]
        return len(old)


class FakeOutbox(Outbox):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add(self, event_type: str, aggregate_id: str, payload: dict) -> None:
        self._db.outbox.append((event_type, aggregate_id, copy.deepcopy(payload)))


class FakeInboxGuard(InboxGuard):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def first_time(self, message_id: str, consumer: str) -> bool:
        if (message_id, consumer) in self._db.inbox:
            return False
        self._db.inbox.add((message_id, consumer))
        return True


# ------------------------------------------------------------------ inventario
class FakeSeatInventory(SeatInventory):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def reserve(self, hold: Hold, now: datetime) -> None:
        keys = [(hold.event_id, seat) for seat in sorted(hold.seat_ids, key=str)]
        for key in keys:
            if key not in self._db.seat_known:
                raise SeatNotFound()
        for key in keys:  # todo o nada: se verifica todo antes de retener
            current = self._db.seat_active.get(key)
            if current is not None and current.held_until >= now:
                raise SeatUnavailable()
        for key in keys:
            self._db.seat_active[key] = SeatAllocation(hold.hold_id, hold.held_until)

    async def confirm(self, hold: Hold) -> None:
        return None  # la asignación pasa de HELD a SOLD; el fake solo necesita que siga ocupada

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        for seat in hold.seat_ids:
            key = (hold.event_id, seat)
            allocation = self._db.seat_active.get(key)
            if allocation is not None and allocation.hold_id == hold.hold_id:
                del self._db.seat_active[key]

    async def quote(self, event_id, seat_ids, zones) -> PriceQuote:
        prices = {}
        for seat in seat_ids:
            if (event_id, seat) not in self._db.seat_known:
                raise SeatNotFound()
            prices[str(seat)] = self._db.seat_known[(event_id, seat)]
        return PriceQuote(self._db.currency, prices)


class FakeZoneInventory(ZoneInventory):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def reserve(self, hold: Hold, now: datetime) -> None:
        for zone, qty in hold.zones:
            if self._db.zone_available.get(zone, 0) < qty:
                raise ZoneSoldOut()
        for zone, qty in hold.zones:
            self._db.zone_available[zone] -= qty

    async def confirm(self, hold: Hold) -> None:
        return None

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        for zone, qty in hold.zones:
            self._db.zone_available[zone] += qty

    async def quote(self, event_id, seat_ids, zones) -> PriceQuote:
        prices = {}
        for zone, _ in zones:
            if zone not in self._db.zone_price:
                raise ZoneNotFound()
            prices[str(zone)] = self._db.zone_price[zone]
        return PriceQuote(self._db.currency, prices)


# ------------------------------------------------------------------ unidad de trabajo
class FakeUnitOfWork(UnitOfWork):
    def __init__(self, db: InMemoryDb):
        self._db = db
        self._snapshot: dict | None = None
        self.holds = FakeHoldRepository(db)
        self.orders = FakeOrderRepository(db)
        self.refunds = FakeRefundRepository(db)
        self.outbox = FakeOutbox(db)
        self.inbox = FakeInboxGuard(db)
        self.idempotency = FakeIdempotencyStore(db)
        self.inventory = (FakeSeatInventory(db), FakeZoneInventory(db))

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


# ------------------------------------------------------------------ Payments
class FakePaymentsClient(PaymentsClient):
    """Contador y guionable: `script` es una cola de resultados (dict) o excepciones a lanzar, en orden.
    `circuit_open` simula el Circuit Breaker abierto (se consulta antes de persistir)."""

    def __init__(self, db: InMemoryDb | None = None):
        self.calls = 0
        self.circuit_open = False
        self.retry_after = 30
        self.script: list = []
        self.last_call: dict | None = None
        self.calls_inside_transaction = 0
        self._db = db

    async def ensure_available(self) -> None:
        if self.circuit_open:
            raise PaymentsUnavailable(retry_after=self.retry_after)

    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        self.calls += 1
        self.last_call = {"order_id": order_id, "amount_minor": amount_minor, "currency": currency}
        if self._db is not None and self._db.transactions_open:
            self.calls_inside_transaction += 1  # la llamada nunca debe ocurrir dentro de una transacción
        if self.script:
            outcome = self.script.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return {"payment_id": f"pay-{order_id}", "status": "SUCCEEDED"}

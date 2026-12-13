"""Fakes en memoria de los puertos de Ticketing (tarea 4.2) para tests de aplicación.

`InMemoryDb` es el "estado persistido"; `FakeUnitOfWork` toma una instantánea al abrir y la restaura si el
bloque falla, de modo que el rollback también revierte el inventario.
"""

import asyncio
import copy
import math
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from tests.shared.fakes import FakeClock as BaseFakeClock
from ticketing_app.application.event_naming import event_version
from ticketing_app.application.ports import (
    CapacityChange,
    CapacityChangeStatus,
    CatalogProjection,
    Clock,
    EventPublisher,
    EventSale,
    EventSaleStatus,
    HoldRepository,
    IdempotencyDecision,
    IdempotencyOutcome,
    IdempotencyRequest,
    IdempotencyStore,
    InboxGuard,
    OrderRepository,
    Outbox,
    OutboxMessage,
    PaymentsClient,
    PriceQuote,
    QueueFlagStatus,
    RefundRepository,
    SeatInventory,
    TicketRepository,
    UnitOfWork,
    ZoneInventory,
)
from ticketing_app.domain.errors import (
    PaymentsUnavailable,
    SeatNotFound,
    SeatUnavailable,
    StaleVersion,
    ZoneNotFound,
    ZoneSoldOut,
)
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.payment_retry import MAX_ATTEMPTS
from ticketing_app.domain.refund import ACTIVE_REFUND_STATUSES, Refund, RefundAuditEntry, RefundStatus
from ticketing_app.domain.ticket import Ticket, TicketStatus
from ticketing_app.infrastructure.tracing import trace_id_var

IDEMPOTENCY_LOCK = timedelta(seconds=30)
IDEMPOTENCY_RETENTION = timedelta(hours=24)
_STATE = (
    "holds", "orders", "refunds", "refund_audit", "tickets", "idempotency", "outbox", "outbox_messages", "inbox", "seat_known", "seat_active", "zone_capacity",
    "zone_available", "zone_price", "event_sales", "zone_capacity_at", "order_created", "queue_flag_at",
)


class FakeClock(BaseFakeClock, Clock):
    """Reloj controlable que además cumple el puerto Clock de ticketing."""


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
        self.refund_audit: list[RefundAuditEntry] = []
        self.idempotency: dict[tuple, dict] = {}
        self.outbox: list[tuple[str, str, dict]] = []  # (tipo, aggregate_id, payload) en orden de alta
        self.tickets: list[Ticket] = []
        self.outbox_messages: dict[str, dict] = {}  # message_id -> mensaje con su estado de publicación
        self.inbox: set[tuple[str, str]] = set()
        self.seat_known: dict[tuple[uuid.UUID, SeatId], int] = {}  # (evento, asiento) -> precio
        self.seat_active: dict[tuple[uuid.UUID, SeatId], SeatAllocation] = {}
        self.zone_capacity: dict[ZoneId, int] = {}
        self.zone_available: dict[ZoneId, int] = {}
        self.zone_price: dict[ZoneId, int] = {}
        self.event_sales: dict[uuid.UUID, EventSale] = {}
        self.zone_capacity_at: dict[ZoneId, datetime] = {}
        self.queue_flag_at: dict[uuid.UUID, datetime] = {}
        self.order_created: dict[OrderId, datetime] = {}
        self.transactions_open = 0

    def add_seat(self, event_id: uuid.UUID, seat_id: SeatId, price_minor: int) -> None:
        self.seat_known[(event_id, seat_id)] = price_minor

    def add_zone(self, zone_id: ZoneId, capacity: int, price_minor: int) -> None:
        self.zone_capacity[zone_id] = capacity
        self.zone_available[zone_id] = capacity
        self.zone_price[zone_id] = price_minor

    def events(self, event_type: str) -> list[dict]:
        return [payload for kind, _, payload in self.outbox if kind == event_type]

    def snapshot(self) -> dict:
        return {name: copy.deepcopy(getattr(self, name)) for name in _STATE}

    def restore(self, snap: dict) -> None:
        for name, value in snap.items():
            setattr(self, name, value)


# ------------------------------------------------------------------ repositorios
class FakeHoldRepository(HoldRepository):
    def __init__(self, db: InMemoryDb, clock=None):
        self._db = db
        self._clock = clock or FakeClock()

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

    async def expire_due(self, now: datetime, limit: int) -> list[HoldId]:
        """Hold, líneas, cupo, orden PENDING_PAYMENT y su evento: la misma expiración que usa la reserva perezosa."""
        due = await self.list_due(now, limit)
        for candidate in due:
            hold = self._db.holds[candidate.hold_id]
            hold.expire()
            for seat in hold.seat_ids:
                allocation = self._db.seat_active.get((hold.event_id, seat))
                if allocation is not None and allocation.hold_id == hold.hold_id:
                    del self._db.seat_active[(hold.event_id, seat)]
            for zone, qty in hold.zones:
                self._db.zone_available[zone] += qty
            for order in self._db.orders.values():
                if order.hold_id == hold.hold_id and order.status == OrderStatus.PENDING_PAYMENT:
                    order.transition_to(OrderStatus.EXPIRED)
                    order.next_payment_attempt_at = None
                    await FakeOutbox(self._db, self._clock).add(
                        "ticketing.order.failed.v1", str(order.order_id),
                        {"order_id": str(order.order_id), "hold_id": str(hold.hold_id), "reason": "EXPIRED", "detail": None},
                    )
        return [h.hold_id for h in due]


class FakeOrderRepository(OrderRepository):
    def __init__(self, db: InMemoryDb, clock=None):
        self._db = db
        self._clock = clock

    async def add(self, order: Order) -> None:
        self._db.orders[order.order_id] = copy.deepcopy(order)
        self._db.order_created[order.order_id] = self._clock.now() if self._clock else datetime.min

    async def list_by_user(self, user_id, status, page: int, page_size: int):
        from ticketing_app.application.ports import OrderSummary

        mine = [o for o in self._db.orders.values() if o.user_id == user_id and (status is None or o.status == status)]
        mine.sort(key=lambda o: (self._db.order_created[o.order_id], str(o.order_id)), reverse=True)
        window = mine[(page - 1) * page_size : page * page_size]
        return [
            OrderSummary(o.order_id, o.hold_id.value, self._db.holds[o.hold_id].event_id, o.status, o.total.amount_minor,
                         o.total.currency, self._db.order_created[o.order_id], o.version)
            for o in window
        ], len(mine)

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
        new = copy.deepcopy(order)
        # La planificación del reintento no se pisa desde una lectura vieja (igual que en PostgreSQL).
        new.payment_attempts = stored.payment_attempts
        pending_without_payment = new.status == OrderStatus.PENDING_PAYMENT and new.payment_id is None
        new.next_payment_attempt_at = stored.next_payment_attempt_at if pending_without_payment else None
        self._db.orders[order.order_id] = new

    def _eligible(self, order: Order, now: datetime) -> bool:
        hold = self._db.holds.get(order.hold_id)
        return (
            order.status == OrderStatus.PENDING_PAYMENT and order.payment_id is None
            and order.payment_attempts < MAX_ATTEMPTS and order.next_payment_attempt_at is not None
            and order.next_payment_attempt_at <= now
            and hold is not None and hold.status == HoldStatus.HELD and hold.held_until > now
        )

    async def claim_payment_retries(self, now: datetime, lease: timedelta, limit: int) -> list[Order]:
        due = sorted((o for o in self._db.orders.values() if self._eligible(o, now)), key=lambda o: o.next_payment_attempt_at)
        claimed = []
        for order in due[:limit]:
            order.payment_attempts += 1
            order.next_payment_attempt_at = now + lease
            claimed.append(copy.deepcopy(order))
        return sorted(claimed, key=lambda o: str(o.order_id))

    async def defer_payment_retries(self, now: datetime, until: datetime) -> int:
        count = 0
        for order in self._db.orders.values():
            if (order.status == OrderStatus.PENDING_PAYMENT and order.payment_id is None
                    and order.payment_attempts < MAX_ATTEMPTS and order.next_payment_attempt_at is not None
                    and order.next_payment_attempt_at <= now):
                order.next_payment_attempt_at = until
                count += 1
        return count

    async def schedule_payment_retry(self, order_id: OrderId, at: datetime | None) -> None:
        order = self._db.orders.get(order_id)
        if order and order.status == OrderStatus.PENDING_PAYMENT and order.payment_id is None:
            order.next_payment_attempt_at = at

    async def release_payment_attempt(self, order_id: OrderId, until: datetime) -> None:
        order = self._db.orders.get(order_id)
        if order and order.status == OrderStatus.PENDING_PAYMENT and order.payment_id is None:
            order.payment_attempts = max(order.payment_attempts - 1, 0)
            order.next_payment_attempt_at = until

    async def list_paid_by_event_batch(
        self, event_id: uuid.UUID, *, after_order_id: uuid.UUID | None, limit: int
    ) -> list[Order]:
        matched = [
            o
            for o in self._db.orders.values()
            if o.status == OrderStatus.PAID
            and o.hold_id in self._db.holds
            and self._db.holds[o.hold_id].event_id == event_id
            and (after_order_id is None or o.order_id.value > after_order_id)
        ]
        matched.sort(key=lambda o: o.order_id.value)
        return [copy.deepcopy(o) for o in matched[:limit]]


class FakeTicketRepository(TicketRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add_many(self, tickets: list[Ticket]) -> None:
        self._db.tickets.extend(tickets)

    async def list_by_order(self, order_id: OrderId) -> list[Ticket]:
        return [t for t in self._db.tickets if t.order_id == order_id]

    async def set_status_by_order(self, order_id: OrderId, status: str) -> None:
        target = TicketStatus(str(status))
        self._db.tickets = [
            replace(t, status=target) if t.order_id == order_id else t
            for t in self._db.tickets
        ]


class FakeRefundRepository(RefundRepository):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def add(self, refund: Refund) -> bool:
        if refund.refund_id in self._db.refunds:
            return False
        if refund.status in ACTIVE_REFUND_STATUSES:
            for existing in self._db.refunds.values():
                if existing.order_id == refund.order_id and existing.status in ACTIVE_REFUND_STATUSES:
                    return False
        self._db.refunds[refund.refund_id] = copy.deepcopy(refund)
        return True

    async def get(self, refund_id: uuid.UUID) -> Refund | None:
        refund = self._db.refunds.get(refund_id)
        return copy.deepcopy(refund) if refund is not None else None

    async def get_active_by_order(self, order_id: OrderId) -> Refund | None:
        for refund in self._db.refunds.values():
            if refund.order_id == order_id and refund.status in ACTIVE_REFUND_STATUSES:
                return copy.deepcopy(refund)
        return None

    async def list_refunds(
        self,
        *,
        user_id: UserId | None,
        status: RefundStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Refund], int]:
        matched = [
            r
            for r in self._db.refunds.values()
            if (user_id is None or r.user_id == user_id) and (status is None or r.status == status)
        ]
        matched.sort(
            key=lambda r: (r.created_at.timestamp() if r.created_at is not None else 0.0, str(r.refund_id)),
            reverse=True,
        )
        window = matched[(page - 1) * page_size : page * page_size]
        return [copy.deepcopy(r) for r in window], len(matched)

    async def save(self, refund: Refund, expected_version: int | None = None) -> None:
        stored = self._db.refunds.get(refund.refund_id)
        if stored is None or (expected_version is not None and stored.version != expected_version):
            raise StaleVersion()
        self._db.refunds[refund.refund_id] = copy.deepcopy(refund)

    async def add_audit(self, entry: RefundAuditEntry) -> None:
        self._db.refund_audit.append(copy.deepcopy(entry))

    async def list_audit(self, refund_id: uuid.UUID) -> list[RefundAuditEntry]:
        return [copy.deepcopy(e) for e in self._db.refund_audit if e.refund_id == refund_id]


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
    def __init__(self, db: InMemoryDb, clock=None):
        self._db = db
        self._clock = clock or FakeClock()

    async def add(self, event_type: str, aggregate_id: str, payload: dict) -> None:
        version = event_version(event_type)
        message = OutboxMessage(
            message_id=str(uuid.uuid4()), type=event_type, version=version, aggregate_id=aggregate_id,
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

    async def reacquire(self, hold: Hold, now: datetime) -> None:
        keys = [(hold.event_id, seat) for seat in sorted(hold.seat_ids, key=str)]
        for key in keys:
            current = self._db.seat_active.get(key)
            if current is not None and current.hold_id != hold.hold_id and current.held_until >= now:
                raise SeatUnavailable()
        for key in keys:
            self._db.seat_active[key] = SeatAllocation(hold.hold_id, datetime.max.replace(tzinfo=now.tzinfo))  # SOLD

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        for seat in hold.seat_ids:
            key = (hold.event_id, seat)
            allocation = self._db.seat_active.get(key)
            if allocation is not None and allocation.hold_id == hold.hold_id:
                del self._db.seat_active[key]

    async def release_sold(self, hold: Hold) -> None:
        await self.release(hold, HoldStatus.RELEASED)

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

    async def reacquire(self, hold: Hold, now: datetime) -> None:
        for zone, qty in hold.zones:
            if self._db.zone_available.get(zone, 0) < qty:
                raise ZoneSoldOut()
        for zone, qty in hold.zones:
            self._db.zone_available[zone] -= qty

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        for zone, qty in hold.zones:
            self._db.zone_available[zone] += qty

    async def release_sold(self, hold: Hold) -> None:
        await self.release(hold, HoldStatus.RELEASED)

    async def quote(self, event_id, seat_ids, zones) -> PriceQuote:
        prices = {}
        for zone, _ in zones:
            if zone not in self._db.zone_price:
                raise ZoneNotFound()
            prices[str(zone)] = self._db.zone_price[zone]
        return PriceQuote(self._db.currency, prices)


class FakeCatalogProjection(CatalogProjection):
    def __init__(self, db: InMemoryDb):
        self._db = db

    async def get_event_sale(self, event_id: uuid.UUID) -> EventSale | None:
        return self._db.event_sales.get(event_id)

    async def upsert_event_sale(
        self,
        event_id: uuid.UUID,
        status: EventSaleStatus,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> bool:
        current = self._db.event_sales.get(event_id)
        if current is not None and current.last_event_at >= occurred_at:
            return False
        self._db.event_sales[event_id] = EventSale(
            event_id,
            status,
            occurred_at,
            requires_queue=current.requires_queue if current else False,
            starts_at=starts_at if starts_at is not None else (current.starts_at if current else None),
        )
        return True

    async def set_requires_queue(
        self,
        event_id: uuid.UUID,
        requires_queue: bool,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> QueueFlagStatus:
        sale = self._db.event_sales.get(event_id)
        if sale is None:
            return QueueFlagStatus.NOT_PROJECTED
        last = self._db.queue_flag_at.get(event_id)
        if last is not None and last >= occurred_at:
            return QueueFlagStatus.STALE
        self._db.event_sales[event_id] = replace(
            sale,
            requires_queue=requires_queue,
            starts_at=starts_at if starts_at is not None else sale.starts_at,
        )
        self._db.queue_flag_at[event_id] = occurred_at
        return QueueFlagStatus.APPLIED

    async def project_sections(self, event_id: uuid.UUID, sections) -> None:
        for section in sections:
            if section.type == "NUMBERED":
                for seat in section.seats:
                    self._db.seat_known.setdefault((event_id, SeatId(seat.seat_id)), section.price_minor)
            elif ZoneId(section.section_id) not in self._db.zone_capacity:
                self._db.add_zone(ZoneId(section.section_id), section.capacity, section.price_minor)

    async def change_zone_capacity(self, zone_id: uuid.UUID, new_capacity: int, occurred_at: datetime) -> CapacityChange:
        zone = ZoneId(zone_id)
        if zone not in self._db.zone_capacity:
            return CapacityChange(CapacityChangeStatus.NOT_PROJECTED)
        last = self._db.zone_capacity_at.get(zone)
        if last is not None and last >= occurred_at:
            return CapacityChange(CapacityChangeStatus.STALE)
        held_and_sold = self._db.zone_capacity[zone] - self._db.zone_available[zone]
        capacity = max(new_capacity, held_and_sold)
        self._db.zone_capacity[zone] = capacity
        self._db.zone_available[zone] = capacity - held_and_sold
        self._db.zone_capacity_at[zone] = occurred_at
        return CapacityChange(CapacityChangeStatus.APPLIED, capacity, capacity - held_and_sold)


# ------------------------------------------------------------------ unidad de trabajo
class FakeUnitOfWork(UnitOfWork):
    def __init__(self, db: InMemoryDb, clock=None):
        self._db = db
        self._snapshot: dict | None = None
        self.holds = FakeHoldRepository(db, clock)
        self.orders = FakeOrderRepository(db, clock)
        self.refunds = FakeRefundRepository(db)
        self.tickets = FakeTicketRepository(db)
        self.outbox = FakeOutbox(db, clock)
        self.inbox = FakeInboxGuard(db)
        self.catalog = FakeCatalogProjection(db)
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

    @asynccontextmanager
    async def savepoint(self):
        snapshot = self._db.snapshot()
        try:
            yield
        except BaseException:
            self._db.restore(snapshot)  # se revierte solo lo hecho dentro del bloque
            raise

    async def try_advisory_lock(self, key: int) -> bool:
        return True  # una sola instancia en memoria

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
        self.history: list[dict] = []
        self.last_call: dict | None = None
        self.calls_inside_transaction = 0
        self._db = db

    async def ensure_available(self) -> None:
        if self.circuit_open:
            raise PaymentsUnavailable(retry_after=self.retry_after)

    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        self.calls += 1
        self.last_call = {"order_id": order_id, "amount_minor": amount_minor, "currency": currency}
        self.history.append(self.last_call)
        if self._db is not None and self._db.transactions_open:
            self.calls_inside_transaction += 1  # la llamada nunca debe ocurrir dentro de una transacción
        if self.script:
            outcome = self.script.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return {"payment_id": f"pay-{order_id}", "status": "SUCCEEDED"}


class FakeEventPublisher(EventPublisher):
    """Publicador fake: registra lo publicado; puede fallar las primeras `fail_times` veces y simular latencia."""

    def __init__(self, fail_times: int = 0, delay: float = 0.0):
        self.published: list[OutboxMessage] = []
        self._fail_times = fail_times
        self._delay = delay

    async def publish(self, message: OutboxMessage) -> None:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError("broker caído")
        self.published.append(message)

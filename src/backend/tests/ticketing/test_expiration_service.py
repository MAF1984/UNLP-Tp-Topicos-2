"""Tarea 10.10: ExpirationService (job de D12): holds y líneas EXPIRED, cupo restituido, orden EXPIRED con evento por Outbox,
un solo trabajador a la vez (advisory lock) y limpieza de claves de idempotencia vencidas."""

import asyncio
import uuid

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient, FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A, make_event, seed_event
from ticketing_app.application.ports import IdempotencyRequest
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId
from ticketing_app.domain.order import OrderStatus

EVENT = uuid.uuid4()
ALICE = Identity(USER_A)


@pytest.fixture
def db():
    d = InMemoryDb()
    d.seats = [SeatId.new() for _ in range(2)]
    for seat in d.seats:
        d.add_seat(EVENT, seat, 1500)
    d.zone = ZoneId.new()
    d.add_zone(d.zone, capacity=10, price_minor=800)
    return d


@pytest.fixture
def uow(db, clock):
    return lambda: FakeUnitOfWork(db, clock)


@pytest.fixture
def expiration(uow, clock):
    from ticketing_app.application.expiration_service import ExpirationService

    return ExpirationService(uow, clock)


async def order_for(db, uow, clock, payment_status="SUCCEEDED"):
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.application.order_service import OrderService

    hold = await HoldService(uow, clock).create_hold(ALICE, event_id=EVENT, seat_ids=db.seats, zones=[(db.zone, 3)])
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": "pay-1", "status": payment_status})
    result = await OrderService(uow, payments, clock).create_order(ALICE, hold.hold_id)
    return db.orders[OrderId.parse(result.body["order_id"])], hold


@pytest.mark.asyncio
async def test_expira_el_hold_libera_el_inventario_y_expira_la_orden_con_su_evento(db, uow, clock, expiration):
    """
    GIVEN una orden PENDING_PAYMENT cuyo hold (2 asientos y 3 entradas de zona) venció
    WHEN corre el job
    THEN el hold queda EXPIRED, los asientos y el cupo vuelven, la orden pasa a EXPIRED y se registra
         ticketing.order.failed.v1 (motivo EXPIRED); una segunda corrida no repite nada
    """
    order, hold = await order_for(db, uow, clock)
    assert await expiration.run_once() == 0  # todavía vigente

    clock.advance(minutes=14)
    assert await expiration.run_once() == 1

    assert db.holds[hold.hold_id].status == HoldStatus.EXPIRED
    assert db.seat_active == {} and db.zone_available[db.zone] == 10
    assert db.orders[order.order_id].status == OrderStatus.EXPIRED
    assert db.events("ticketing.order.failed.v1") == [{
        "order_id": str(order.order_id), "hold_id": str(hold.hold_id), "reason": "EXPIRED", "detail": None}]
    assert await expiration.run_once() == 0 and len(db.events("ticketing.order.failed.v1")) == 1


@pytest.mark.asyncio
async def test_una_orden_ya_pagada_no_se_toca_aunque_su_hold_siga_en_la_base(db, uow, clock, expiration):
    """GIVEN una orden PAID con su hold SOLD WHEN pasa el tiempo y corre el job THEN no se expira nada"""
    order, hold = await order_for(db, uow, clock)
    db.holds[hold.hold_id].mark_sold()
    db.orders[order.order_id].transition_to(OrderStatus.PAID)
    clock.advance(hours=1)
    assert await expiration.run_once() == 0
    assert db.orders[order.order_id].status == OrderStatus.PAID and db.holds[hold.hold_id].status == HoldStatus.SOLD


@pytest.mark.asyncio
async def test_unknown_vencido_el_ttl_expira_la_orden_libera_el_inventario_y_un_exito_posterior_es_pago_tardio(db, uow, clock, expiration):
    """
    GIVEN un pago UNKNOWN que no se resolvió dentro del TTL
    WHEN corre el job y después llega el éxito
    THEN la orden pasa a EXPIRED con el inventario liberado, y el éxito entra por pago tardío (readquiere y queda PAID)
    """
    from ticketing_app.application.event_consumer import process_event_retrying
    from ticketing_app.application.payment_events_handler import PaymentEventsHandler

    order, hold = await order_for(db, uow, clock, payment_status="UNKNOWN")
    clock.advance(minutes=14)
    await expiration.run_once()
    assert db.orders[order.order_id].status == OrderStatus.EXPIRED and db.seat_active == {}

    envelope = {"message_id": str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1,
                "occurred_at": "x", "trace_id": "t", "aggregate_id": "pay-1",
                "payload": {"payment_id": "pay-1", "order_id": str(order.order_id), "amount_minor": 1, "currency": "ARS"}}
    await process_event_retrying(uow, envelope, "ticketing", PaymentEventsHandler(uow, clock).handle)

    assert db.orders[order.order_id].status == OrderStatus.PAID and len(db.seat_active) == 2


@pytest.mark.asyncio
async def test_si_otra_instancia_tiene_el_bloqueo_el_job_no_hace_nada(db, uow, clock, expiration, monkeypatch):
    """GIVEN que otra instancia ya tiene el advisory lock WHEN corre el job THEN no expira nada (solo una instancia trabaja)"""
    order, hold = await order_for(db, uow, clock)
    clock.advance(minutes=14)

    async def busy(self, key):
        return False

    monkeypatch.setattr(FakeUnitOfWork, "try_advisory_lock", busy)
    assert await expiration.run_once() == 0
    assert db.holds[hold.hold_id].status == HoldStatus.HELD


@pytest.mark.asyncio
async def test_el_ciclo_tambien_limpia_las_claves_de_idempotencia_de_mas_de_24_horas(db, uow, clock, expiration):
    """
    GIVEN una clave de idempotencia de hace 25 h y otra de hace 1 h
    WHEN corre el ciclo de expiración
    THEN borra solo la vencida (IdempotencyCleanupService.run_once forma parte del ciclo)
    """
    store = FakeUnitOfWork(db, clock).idempotency
    old = IdempotencyRequest(user_id=USER_A, method="POST", route="/holds", key="vieja", request_hash="h")
    fresh = IdempotencyRequest(user_id=USER_A, method="POST", route="/holds", key="reciente", request_hash="h")
    await store.begin(old, clock.now())
    clock.advance(hours=24)
    await store.begin(fresh, clock.now())
    clock.advance(hours=1)

    await expiration.run_once()

    assert {pk[3] for pk in db.idempotency} == {"reciente"}


@pytest.mark.asyncio
async def test_run_forever_expira_y_se_detiene(db, uow, clock, expiration):
    """GIVEN el job en bucle (0,05 s) WHEN hay un hold vencido y se pide detener THEN lo expira y termina"""
    order, hold = await order_for(db, uow, clock)
    clock.advance(minutes=14)
    stop = asyncio.Event()
    task = asyncio.create_task(expiration.run_forever(stop, interval=0.05))
    for _ in range(40):
        if db.orders[order.order_id].status == OrderStatus.EXPIRED:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert db.orders[order.order_id].status == OrderStatus.EXPIRED


# ------------------------------------------------------------------ contra PostgreSQL
@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


async def pg_order(pg_uow, engine, clock, user=ALICE, seats=("A1",), zones=None):
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.application.order_service import OrderService

    event = await seed_event(engine, make_event(seats=seats, zones=zones or {}))
    holds = HoldService(pg_uow, clock)
    hold = await holds.create_hold(
        user, event_id=uuid.UUID(event.event_id),
        seat_ids=[SeatId.parse(event.seats[s]) for s in seats],
        zones=[(ZoneId.parse(event.zones[z]), q) for z, q in (zones or {}).items()],
    )
    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    result = await OrderService(pg_uow, payments, clock).create_order(user, hold.hold_id)
    return event, hold, OrderId.parse(result.body["order_id"])


@pytest.mark.asyncio
async def test_postgres_dos_instancias_en_paralelo_no_duplican_el_efecto(engine, pg_uow, clock):
    """
    GIVEN 6 holds vencidos de zona con su orden pendiente
    WHEN dos instancias del job corren a la vez (advisory lock y SKIP LOCKED)
    THEN entre las dos expiran los 6 una sola vez: el cupo vuelve exactamente a la capacidad y hay un evento por orden
    """
    from tests.ticketing.inventory_invariants import assert_inventory_invariants
    from tests.ticketing.support_ticketing import scalar
    from ticketing_app.application.expiration_service import ExpirationService

    for _ in range(6):
        await pg_order(pg_uow, engine, clock, seats=(), zones={"GA": 2})
    clock.advance(minutes=14)
    services = [ExpirationService(pg_uow, clock) for _ in range(2)]

    counts = await asyncio.gather(*[s.run_once() for s in services])
    await ExpirationService(pg_uow, clock).run_once()  # por si el lock dejó a una instancia sin trabajar

    assert sum(counts) <= 6
    assert await scalar(engine, "SELECT count(*) FROM orders WHERE status = 'EXPIRED'") == 6
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.failed.v1'") == 6
    assert await scalar(engine, "SELECT sum(available) FROM zone_inventory") == await scalar(engine, "SELECT sum(capacity) FROM zone_inventory")
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_postgres_la_reserva_perezosa_expira_tambien_la_orden_y_el_pago_posterior_entra_como_tardio(engine, pg_uow, clock):
    """
    GIVEN una orden pendiente cuyo hold venció sin que el job corriera, y otro cliente que pide el mismo asiento
    WHEN la reserva expira el hold de forma perezosa
    THEN la orden también queda EXPIRED con su evento (la misma expiración que el job) y un pago posterior se trata como
         pago tardío: FAILED_LATE_PAYMENT con reembolso (el asiento ya es del otro cliente), no UnhandledPaymentState
    """
    from tests.ticketing.support_ticketing import USER_B, scalar
    from ticketing_app.application.event_consumer import process_event_retrying
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.application.payment_events_handler import PaymentEventsHandler

    event, hold, order_id = await pg_order(pg_uow, engine, clock)
    clock.advance(minutes=14)
    other = await HoldService(pg_uow, clock).create_hold(
        Identity(USER_B), event_id=uuid.UUID(event.event_id), seat_ids=[SeatId.parse(event.seats["A1"])], zones=()
    )
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "EXPIRED"
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.failed.v1'") == 1

    envelope = {"message_id": str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1, "occurred_at": "x",
                "trace_id": "t", "aggregate_id": "pay-1",
                "payload": {"payment_id": "pay-1", "order_id": str(order_id), "amount_minor": 1500, "currency": "ARS"}}
    await process_event_retrying(pg_uow, envelope, "ticketing", PaymentEventsHandler(pg_uow, clock).handle)

    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "FAILED_LATE_PAYMENT"
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.requested.v1'") == 1
    assert await scalar(engine, "SELECT hold_id FROM seat_allocation WHERE status = 'HELD'") == other.hold_id.value

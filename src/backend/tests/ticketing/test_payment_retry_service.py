"""Tareas 10.3 y 10.4: reintento acotado del inicio de pago (D7): claim con lease, llamada fuera de transacción, backoff."""

import asyncio
import random
import uuid
from datetime import timedelta

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient, FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A
from ticketing_app.domain.errors import PaymentsCallFailed, PaymentsRejected, PaymentsUnavailable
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
def payments(db):
    return FakePaymentsClient(db)


@pytest.fixture
def retries(db, clock, payments):
    from ticketing_app.application.payment_retry_service import PaymentRetryService

    return PaymentRetryService(lambda: FakeUnitOfWork(db, clock), payments, clock, rng=random.Random(7))


async def failed_order(db, clock, payments, *, initial_failures=1):
    """Una orden cuya llamada inicial (y las siguientes guionadas) falló de forma transitoria."""
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.application.order_service import OrderService

    uow = lambda: FakeUnitOfWork(db, clock)  # noqa: E731
    hold = await HoldService(uow, clock).create_hold(
        ALICE, event_id=EVENT, seat_ids=db.seats[:2], zones=[(db.zone, 2)]
    )
    payments.script.extend(PaymentsCallFailed() for _ in range(initial_failures))
    result = await OrderService(uow, payments, clock).create_order(ALICE, hold.hold_id)
    return db.orders[OrderId.parse(result.body["order_id"])], hold


def wait_for_next(clock, order, db):
    """Avanza el reloj hasta el próximo reintento programado de la orden."""
    stored = db.orders[order.order_id]
    clock.advance(seconds=(stored.next_payment_attempt_at - clock.now()).total_seconds() + 0.001)


@pytest.mark.asyncio
async def test_reintenta_con_la_misma_clave_y_registra_el_pago_cuando_responde(retries, db, clock, payments):
    """
    GIVEN una orden cuya llamada inicial falló
    WHEN vence el primer reintento y Payments responde
    THEN se llama con Idempotency-Key = order_id (la misma que la inicial), se registra el payment_id y la orden sigue PENDING_PAYMENT
    """
    order, _ = await failed_order(db, clock, payments)
    assert await retries.run_once() == 0  # todavía no venció
    wait_for_next(clock, order, db)

    assert await retries.run_once() == 1

    assert [call["order_id"] for call in payments.history] == [str(order.order_id)] * 2
    stored = db.orders[order.order_id]
    assert (stored.status, stored.payment_id is not None, stored.payment_attempts) == (OrderStatus.PENDING_PAYMENT, True, 2)
    assert stored.next_payment_attempt_at is None  # con pago registrado el reintento se corta
    clock.advance(minutes=1)
    assert await retries.run_once() == 0 and len(payments.history) == 2


@pytest.mark.asyncio
async def test_backoff_de_2_4_y_8_segundos_con_jitter_y_a_lo_sumo_3_reintentos(retries, db, clock, payments):
    """
    GIVEN una orden y una Payments que sigue fallando
    WHEN se agotan los reintentos
    THEN las esperas son ~2, ~4 y ~8 s (±25 %), el total de llamadas es 4 (inicial + 3) y luego no hay más
    """
    order, _ = await failed_order(db, clock, payments, initial_failures=4)
    waits = []
    for expected_calls in (2, 3, 4):
        stored = db.orders[order.order_id]
        waits.append((stored.next_payment_attempt_at - clock.now()).total_seconds())
        wait_for_next(clock, order, db)
        await retries.run_once()
        assert len(payments.history) == expected_calls
    for wait, nominal in zip(waits, (2, 4, 8), strict=True):
        assert nominal * 0.75 <= wait <= nominal * 1.25
    final = db.orders[order.order_id]
    assert final.payment_attempts == 4 and final.next_payment_attempt_at is None
    clock.advance(hours=1)
    assert await retries.run_once() == 0 and len(payments.history) == 4


@pytest.mark.asyncio
async def test_con_el_breaker_abierto_no_llama_no_consume_intento_y_reprograma_al_fin_de_la_apertura(retries, db, clock, payments):
    """
    GIVEN una orden con reintento vencido y el breaker de Payments abierto (30 s)
    WHEN corre el job
    THEN no llama a Payments, no consume intento y reprograma el reintento al fin de la apertura; recuperado, reintenta
    """
    order, _ = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    payments.circuit_open, payments.retry_after = True, 30
    calls = len(payments.history)

    assert await retries.run_once() == 0

    stored = db.orders[order.order_id]
    assert len(payments.history) == calls and stored.payment_attempts == 1
    assert stored.next_payment_attempt_at == clock.now() + timedelta(seconds=30)
    payments.circuit_open = False
    assert await retries.run_once() == 0  # sigue dentro de la apertura reprogramada
    clock.advance(seconds=31)
    assert await retries.run_once() == 1 and db.orders[order.order_id].payment_attempts == 2


@pytest.mark.asyncio
async def test_se_corta_con_el_hold_vencido_o_con_el_pago_ya_registrado(retries, db, clock, payments):
    """
    GIVEN una orden con reintento vencido cuyo hold ya venció, y otra que ya tiene payment_id
    WHEN corre el job
    THEN ninguna recibe una llamada a Payments
    """
    expired, _ = await failed_order(db, clock, payments)
    clock.advance(minutes=14)  # 10 min de TTL + 3 de extensión: el hold venció
    stored = db.orders[expired.order_id]
    assert stored.next_payment_attempt_at < clock.now()
    calls = len(payments.history)
    assert await retries.run_once() == 0 and len(payments.history) == calls

    paid = db.orders[expired.order_id]
    paid.payment_id = "pay-ya-registrado"
    db.holds[paid.hold_id].held_until = clock.now() + timedelta(minutes=5)  # hold vigente otra vez
    assert await retries.run_once() == 0 and len(payments.history) == calls


@pytest.mark.asyncio
async def test_la_llamada_a_payments_ocurre_sin_transaccion_abierta(retries, db, clock, payments):
    """GIVEN un reintento vencido WHEN corre el job THEN al llamar a Payments no hay ninguna transacción abierta"""
    order, _ = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    before = payments.calls_inside_transaction
    await retries.run_once()
    assert payments.calls_inside_transaction == before


@pytest.mark.asyncio
async def test_si_el_proceso_muere_tras_el_claim_el_lease_vencido_permite_reclamarla_de_nuevo(retries, db, clock, payments):
    """
    GIVEN una orden reclamada (lease de 15 s) cuyo proceso murió antes de llamar a Payments
    WHEN pasa menos y luego más que el lease
    THEN antes no se puede reclamar y después sí, con el intento ya contado
    """
    order, _ = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    async with FakeUnitOfWork(db, clock) as uow:
        claimed = await uow.orders.claim_payment_retries(clock.now(), timedelta(seconds=15), 10)
    assert [o.payment_attempts for o in claimed] == [2]  # el proceso "murió" acá: no llamó ni guardó resultado

    clock.advance(seconds=14)
    assert await retries.run_once() == 0
    clock.advance(seconds=2)
    assert await retries.run_once() == 1
    assert db.orders[order.order_id].payment_attempts == 3 and db.orders[order.order_id].payment_id


@pytest.mark.asyncio
async def test_si_el_breaker_se_abre_entre_el_claim_y_la_llamada_se_devuelve_el_intento(retries, db, clock, payments):
    """
    GIVEN un reintento reclamado y un breaker que se abre justo antes de la llamada
    WHEN create_payment lanza PaymentsUnavailable
    THEN el intento reclamado se devuelve (payment_attempts vuelve a 1) y se reprograma al fin de la apertura
    """
    order, _ = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    payments.script.append(PaymentsUnavailable(retry_after=20))

    await retries.run_once()

    stored = db.orders[order.order_id]
    assert stored.payment_attempts == 1 and stored.next_payment_attempt_at == clock.now() + timedelta(seconds=20)


@pytest.mark.asyncio
async def test_un_rechazo_4xx_en_el_reintento_falla_la_orden_libera_el_hold_y_no_se_reintenta_mas(retries, db, clock, payments):
    """
    GIVEN un reintento que Payments rechaza con 4xx
    WHEN corre el job
    THEN la orden pasa a FAILED con motivo, el hold se libera y los reintentos siguientes no llaman a Payments
    """
    order, hold = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    payments.script.append(PaymentsRejected(status=422, upstream_code="IDEMPOTENCY_KEY_REUSED"))

    await retries.run_once()

    stored = db.orders[order.order_id]
    assert (stored.status, stored.failure_reason) == (OrderStatus.FAILED, "PAYMENTS_REJECTED")
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED and db.zone_available[db.zone] == 10
    assert db.events("ticketing.order.failed.v1")[0]["reason"] == "PAYMENTS_REJECTED"
    calls = len(payments.history)
    clock.advance(hours=1)
    assert await retries.run_once() == 0 and len(payments.history) == calls


@pytest.mark.asyncio
async def test_run_forever_reintenta_y_se_detiene(retries, db, clock, payments):
    """GIVEN el job en bucle (0,05 s) WHEN hay un reintento vencido y se pide detener THEN lo procesa y termina"""
    order, _ = await failed_order(db, clock, payments)
    wait_for_next(clock, order, db)
    stop = asyncio.Event()
    task = asyncio.create_task(retries.run_forever(stop, interval=0.05))
    for _ in range(40):
        if db.orders[order.order_id].payment_id:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert db.orders[order.order_id].payment_id


@pytest.mark.asyncio
async def test_dos_instancias_en_paralelo_contra_postgres_no_reclaman_la_misma_orden(engine, clock):
    """
    GIVEN una orden con reintento vencido en PostgreSQL y una Payments lenta
    WHEN dos instancias del job corren a la vez
    THEN Payments recibe una sola llamada (el claim con SKIP LOCKED y el lease lo garantizan)
    """
    from tests.ticketing.contract_orders import seed_order
    from ticketing_app.application.payment_retry_service import PaymentRetryService
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    uow = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    order = await seed_order(uow, clock)
    slow = FakePaymentsClient()
    original = slow.create_payment

    async def delayed(**kwargs):
        await asyncio.sleep(0.15)
        return await original(**kwargs)

    slow.create_payment = delayed
    services = [PaymentRetryService(uow, slow, clock, rng=random.Random(i)) for i in range(2)]

    processed = await asyncio.gather(*[s.run_once() for s in services])

    assert sum(processed) == 1 and slow.calls == 1
    async with uow() as tx:
        stored = await tx.orders.get(order.order_id)
    assert stored.payment_id and stored.payment_attempts == 2

"""Tareas 10.5 a 10.9: consumidor de eventos de Payments en Ticketing (confirmación, fallo, pago tardío, estado final y
resultado de reembolsos), con inbox idempotente."""

import logging
import uuid

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient, FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A, USER_B
from ticketing_app.domain.errors import UnhandledPaymentState
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId
from ticketing_app.domain.order import OrderStatus
from ticketing_app.domain.refund import RefundStatus

EVENT = uuid.uuid4()
ALICE, BOB = Identity(USER_A), Identity(USER_B)


@pytest.fixture
def db():
    d = InMemoryDb()
    d.seats = [SeatId.new() for _ in range(3)]
    for seat in d.seats:
        d.add_seat(EVENT, seat, 1500)
    d.zone = ZoneId.new()
    d.add_zone(d.zone, capacity=10, price_minor=800)
    return d


@pytest.fixture
def uow(db, clock):
    return lambda: FakeUnitOfWork(db, clock)


@pytest.fixture
def holds(uow, clock):
    from ticketing_app.application.hold_service import HoldService

    return HoldService(uow, clock)


@pytest.fixture
def handler(uow, clock):
    from ticketing_app.application.payment_events_handler import PaymentEventsHandler

    return PaymentEventsHandler(uow, clock)


async def pending_order(db, uow, clock, holds, identity=ALICE, seats=2, zone_qty=2, payment_status="SUCCEEDED"):
    """Una orden PENDING_PAYMENT con su pago ya registrado (como tras un POST /orders normal)."""
    from ticketing_app.application.order_service import OrderService

    hold = await holds.create_hold(
        identity, event_id=EVENT, seat_ids=db.seats[:seats], zones=[(db.zone, zone_qty)] if zone_qty else ()
    )
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": "pay-1", "status": payment_status})
    result = await OrderService(uow, payments, clock).create_order(identity, hold.hold_id)
    return db.orders[OrderId.parse(result.body["order_id"])], hold


def event(kind, order, payment_id="pay-1", message_id=None, **payload):
    base = {"payment_id": payment_id, "order_id": str(order.order_id), "amount_minor": 4600, "currency": "ARS"}
    return {
        "message_id": message_id or str(uuid.uuid4()), "type": f"payments.payment.{kind}.v1", "version": 1,
        "occurred_at": "2026-11-23T12:00:00+00:00", "trace_id": "t", "aggregate_id": payment_id,
        "payload": {**base, **payload},
    }


async def deliver(uow, handler, envelope):
    from ticketing_app.application.event_consumer import process_event_retrying

    return await process_event_retrying(uow, envelope, "ticketing", handler.handle)


# ------------------------------------------------------------------ 10.5: pago exitoso a tiempo
@pytest.mark.asyncio
async def test_pago_exitoso_a_tiempo_vende_el_hold_paga_la_orden_emite_tickets_y_publica_order_paid(db, uow, clock, holds, handler):
    """
    GIVEN una orden PENDING_PAYMENT con su hold HELD vigente (2 asientos y 2 entradas de zona)
    WHEN llega payments.payment.succeeded.v1
    THEN el hold queda SOLD, la orden PAID, se emiten 4 tickets y se registra ticketing.order.paid.v1; el inventario sigue ocupado
    """
    order, hold = await pending_order(db, uow, clock, holds)

    assert await deliver(uow, handler, event("succeeded", order)) is True

    paid = db.orders[order.order_id]
    assert (paid.status, paid.payment_id) == (OrderStatus.PAID, "pay-1")
    assert db.holds[hold.hold_id].status == HoldStatus.SOLD
    assert len(db.tickets) == 4 and {t.order_id for t in db.tickets} == {order.order_id}
    assert db.events("ticketing.order.paid.v1") == [{
        "order_id": str(order.order_id), "hold_id": str(hold.hold_id), "payment_id": "pay-1",
        "total_minor": 4600, "currency": "ARS",
        "user_id": str(order.user_id), "event_id": str(hold.event_id)}]
    assert len(db.seat_active) == 2 and db.zone_available[db.zone] == 8


@pytest.mark.asyncio
async def test_la_entrega_repetida_3_veces_produce_un_solo_efecto(db, uow, clock, holds, handler):
    """GIVEN el mismo payments.payment.succeeded.v1 WHEN el broker lo entrega 3 veces más THEN hay un solo pago, tickets y evento"""
    order, _ = await pending_order(db, uow, clock, holds)
    message = event("succeeded", order)
    results = [await deliver(uow, handler, message) for _ in range(4)]
    assert results == [True, False, False, False]
    assert len(db.tickets) == 4 and len(db.events("ticketing.order.paid.v1")) == 1 and db.events("payments.refund.requested.v1") == []


@pytest.mark.asyncio
async def test_un_evento_de_una_orden_desconocida_se_ignora_sin_error(db, uow, clock, handler, caplog):
    """GIVEN un pago exitoso de una orden que no existe WHEN se procesa THEN no falla ni cambia nada, y queda un aviso en el log"""
    ghost = type("O", (), {"order_id": OrderId.new()})()
    with caplog.at_level(logging.WARNING):
        assert await deliver(uow, handler, event("succeeded", ghost)) is True
    assert db.orders == {} and db.outbox == []


# ------------------------------------------------------------------ 10.6: pago fallido
@pytest.mark.asyncio
async def test_pago_fallido_libera_el_hold_restituye_el_cupo_y_falla_la_orden(db, uow, clock, holds, handler):
    """
    GIVEN una orden PENDING_PAYMENT con asientos y 2 entradas de zona retenidas
    WHEN llega payments.payment.failed.v1
    THEN el hold queda RELEASED, los asientos y el cupo vuelven, la orden FAILED y se publica ticketing.order.failed.v1
    """
    order, hold = await pending_order(db, uow, clock, holds)

    await deliver(uow, handler, event("failed", order, reason="REJECTED"))

    failed = db.orders[order.order_id]
    assert (failed.status, failed.failure_reason) == (OrderStatus.FAILED, "PAYMENT_FAILED")
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED
    assert db.seat_active == {} and db.zone_available[db.zone] == 10 and db.tickets == []
    assert db.events("ticketing.order.failed.v1") == [{
        "order_id": str(order.order_id), "hold_id": str(hold.hold_id), "reason": "PAYMENT_FAILED", "detail": "REJECTED"}]


@pytest.mark.asyncio
async def test_un_pago_fallido_sobre_una_orden_que_ya_no_esta_pendiente_no_cambia_nada(db, uow, clock, holds, handler):
    """GIVEN una orden ya PAID WHEN llega un payment.failed THEN se ignora (idempotente) sin tocar la orden ni el inventario"""
    order, _ = await pending_order(db, uow, clock, holds)
    await deliver(uow, handler, event("succeeded", order))
    await deliver(uow, handler, event("failed", order, payment_id="pay-2"))
    assert db.orders[order.order_id].status == OrderStatus.PAID and len(db.events("ticketing.order.failed.v1")) == 0


# ------------------------------------------------------------------ 10.7: pago tardío
async def expire(db, clock, holds):
    clock.advance(minutes=14)  # TTL de 10 min + 3 de extensión + 1
    await holds.expire_due()


@pytest.mark.asyncio
async def test_pago_tardio_con_inventario_libre_readquiere_y_paga(db, uow, clock, holds, handler):
    """
    GIVEN una orden EXPIRED cuyo inventario sigue libre
    WHEN llega el pago exitoso
    THEN se readquieren los asientos y el cupo, el hold pasa a SOLD, la orden a PAID, se emiten tickets y order.paid
    """
    order, hold = await pending_order(db, uow, clock, holds)
    await expire(db, clock, holds)
    assert db.orders[order.order_id].status == OrderStatus.EXPIRED and db.zone_available[db.zone] == 10

    await deliver(uow, handler, event("succeeded", order))

    assert db.orders[order.order_id].status == OrderStatus.PAID
    assert db.holds[hold.hold_id].status == HoldStatus.SOLD
    assert len(db.seat_active) == 2 and db.zone_available[db.zone] == 8 and len(db.tickets) == 4
    assert len(db.events("ticketing.order.paid.v1")) == 1 and db.events("payments.refund.requested.v1") == []


@pytest.mark.asyncio
async def test_pago_tardio_con_asiento_vendido_a_otro_falla_reembolsa_y_no_retiene_nada(db, uow, clock, holds, handler):
    """
    GIVEN una orden EXPIRED cuyo segundo asiento fue comprado por otro cliente
    WHEN llega el pago exitoso
    THEN la orden queda FAILED_LATE_PAYMENT, se pide el reembolso (refund_id determinístico) y no queda retenido ni el
         asiento libre ni el cupo de zona (todo o nada); el otro cliente conserva su asiento
    """
    order, hold = await pending_order(db, uow, clock, holds)
    await expire(db, clock, holds)
    other = await holds.create_hold(BOB, event_id=EVENT, seat_ids=[hold.seat_ids[1]], zones=())

    await deliver(uow, handler, event("succeeded", order))

    late = db.orders[order.order_id]
    assert (late.status, late.payment_id) == (OrderStatus.FAILED_LATE_PAYMENT, "pay-1")
    assert db.holds[hold.hold_id].status == HoldStatus.EXPIRED and db.tickets == []
    assert {k[1] for k in db.seat_active} == {hold.seat_ids[1]} and db.seat_active[(EVENT, hold.seat_ids[1])].hold_id == other.hold_id
    assert db.zone_available[db.zone] == 10
    assert len(db.refunds) == 1
    refund = next(iter(db.refunds.values()))
    assert refund.status == RefundStatus.REFUND_IN_PROGRESS
    assert db.events("payments.refund.requested.v1") == [{
        "payment_id": "pay-1", "refund_id": str(refund.refund_id), "order_id": str(order.order_id)}]
    assert db.events("ticketing.order.paid.v1") == []


@pytest.mark.asyncio
async def test_pago_tardio_con_la_zona_agotada_tambien_falla_y_reembolsa(db, uow, clock, holds, handler):
    """GIVEN una orden EXPIRED y la zona agotada por otro cliente WHEN llega el pago THEN FAILED_LATE_PAYMENT con reembolso y sin retener asientos"""
    order, hold = await pending_order(db, uow, clock, holds)
    await expire(db, clock, holds)
    await holds.create_hold(BOB, event_id=EVENT, seat_ids=(), zones=[(db.zone, 8)])
    await holds.create_hold(BOB, event_id=EVENT, seat_ids=(), zones=[(db.zone, 2)])
    assert db.zone_available[db.zone] == 0

    await deliver(uow, handler, event("succeeded", order))

    assert db.orders[order.order_id].status == OrderStatus.FAILED_LATE_PAYMENT
    assert db.seat_active == {} and len(db.events("payments.refund.requested.v1")) == 1


@pytest.mark.asyncio
async def test_el_pago_tardio_repetido_no_genera_un_segundo_reembolso(db, uow, clock, holds, handler):
    """
    GIVEN un pago tardío ya resuelto como FAILED_LATE_PAYMENT con su reembolso solicitado
    WHEN el broker entrega de nuevo el evento, y luego llega otro mensaje del mismo pago con otro message_id
    THEN no se registra una segunda solicitud de reembolso
    """
    order, hold = await pending_order(db, uow, clock, holds)
    await expire(db, clock, holds)
    await holds.create_hold(BOB, event_id=EVENT, seat_ids=[hold.seat_ids[0]], zones=())
    message = event("succeeded", order)
    await deliver(uow, handler, message)
    await deliver(uow, handler, message)
    await deliver(uow, handler, event("succeeded", order))
    assert len(db.events("payments.refund.requested.v1")) == 1 and len(db.refunds) == 1


# ---------------------------------------------- 10.7: pago exitoso sobre una orden en estado final
@pytest.mark.asyncio
async def test_segundo_pago_exitoso_sobre_una_orden_paid_solo_pide_reembolso_y_loguea(db, uow, clock, holds, handler, caplog):
    """
    GIVEN una orden PAID confirmada por el pago P1
    WHEN llega el pago exitoso de otro pago P2 de la misma orden
    THEN la orden y el inventario no cambian, se solicita el reembolso de P2 y el log contiene order_id y payment_id
    """
    order, _ = await pending_order(db, uow, clock, holds)
    await deliver(uow, handler, event("succeeded", order))
    tickets, seats = len(db.tickets), dict(db.seat_active)

    with caplog.at_level(logging.WARNING):
        await deliver(uow, handler, event("succeeded", order, payment_id="pay-2"))

    assert db.orders[order.order_id].status == OrderStatus.PAID and db.orders[order.order_id].payment_id == "pay-1"
    assert len(db.tickets) == tickets and db.seat_active == seats
    assert len(db.refunds) == 1
    refund = next(iter(db.refunds.values()))
    assert db.events("payments.refund.requested.v1") == [{
        "payment_id": "pay-2", "refund_id": str(refund.refund_id), "order_id": str(order.order_id)}]
    assert any(str(order.order_id) in r.getMessage() and "pay-2" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_la_redelivery_del_pago_que_ya_pago_la_orden_no_genera_reembolso(db, uow, clock, holds, handler):
    """GIVEN una orden PAID por P1 WHEN llega otro mensaje (otro message_id) del MISMO pago P1 THEN se ignora: no hay reembolso"""
    order, _ = await pending_order(db, uow, clock, holds)
    await deliver(uow, handler, event("succeeded", order))
    await deliver(uow, handler, event("succeeded", order))
    assert db.events("payments.refund.requested.v1") == [] and len(db.events("ticketing.order.paid.v1")) == 1


@pytest.mark.asyncio
async def test_pago_exitoso_sobre_una_orden_failed_no_cambia_la_orden_y_pide_reembolso(db, uow, clock, holds, handler):
    """GIVEN una orden FAILED (pago rechazado) WHEN llega un pago exitoso THEN la orden sigue FAILED y se pide el reembolso"""
    order, _ = await pending_order(db, uow, clock, holds)
    await deliver(uow, handler, event("failed", order))
    await deliver(uow, handler, event("succeeded", order, payment_id="pay-9"))
    assert db.orders[order.order_id].status == OrderStatus.FAILED
    assert len(db.events("payments.refund.requested.v1")) == 1 and db.events("ticketing.order.paid.v1") == []


@pytest.mark.asyncio
async def test_una_combinacion_no_prevista_falla_en_lugar_de_decidirse_en_silencio(db, uow, clock, holds, handler):
    """GIVEN una orden PENDING_PAYMENT cuyo hold quedó RELEASED por otra vía WHEN llega el pago THEN UnhandledPaymentState (va a reintento/DLQ)"""
    order, hold = await pending_order(db, uow, clock, holds)
    db.holds[hold.hold_id].status = HoldStatus.RELEASED  # la API ya lo impide (HOLD_HAS_ORDER): se fuerza el estado
    with pytest.raises(UnhandledPaymentState):
        await deliver(uow, handler, event("succeeded", order))


# ------------------------------------------------------------------ 10.8: pago UNKNOWN
@pytest.mark.asyncio
async def test_unknown_dentro_del_ttl_deja_la_orden_pendiente_y_el_hold_vigente_y_luego_se_resuelve(db, uow, clock, holds, handler):
    """
    GIVEN un POST /orders cuyo pago quedó UNKNOWN (202 de Payments)
    WHEN pasa un rato dentro del TTL y luego llega el éxito
    THEN mientras tanto la orden sigue PENDING_PAYMENT con el hold HELD sin liberar; al llegar el éxito queda PAID
    """
    order, hold = await pending_order(db, uow, clock, holds, payment_status="UNKNOWN")
    clock.advance(minutes=5)
    assert db.orders[order.order_id].status == OrderStatus.PENDING_PAYMENT and db.holds[hold.hold_id].status == HoldStatus.HELD
    assert len(db.seat_active) == 2

    await deliver(uow, handler, event("succeeded", order))
    assert db.orders[order.order_id].status == OrderStatus.PAID


@pytest.mark.asyncio
async def test_unknown_resuelto_como_fallo_libera_el_inventario(db, uow, clock, holds, handler):
    """GIVEN un pago UNKNOWN WHEN se resuelve como fallido dentro del TTL THEN la orden FAILED y el hold RELEASED"""
    order, hold = await pending_order(db, uow, clock, holds, payment_status="UNKNOWN")
    await deliver(uow, handler, event("failed", order))
    assert db.orders[order.order_id].status == OrderStatus.FAILED and db.holds[hold.hold_id].status == HoldStatus.RELEASED
    assert db.seat_active == {} and db.zone_available[db.zone] == 10


# ------------------------------------------------------------------ 10.9: resultado de reembolsos
async def requested_refund(db, uow, clock, holds, handler):
    order, hold = await pending_order(db, uow, clock, holds)
    await expire(db, clock, holds)
    await holds.create_hold(BOB, event_id=EVENT, seat_ids=[hold.seat_ids[0]], zones=())
    await deliver(uow, handler, event("succeeded", order))
    return order, next(iter(db.refunds.keys()))


def refund_event(kind, order, refund_id, message_id=None, **extra):
    return {
        "message_id": message_id or str(uuid.uuid4()), "type": f"payments.refund.{kind}.v1", "version": 1,
        "occurred_at": "2026-11-23T12:00:00+00:00", "trace_id": "t", "aggregate_id": "pay-1",
        "payload": {"payment_id": "pay-1", "refund_id": str(refund_id), **extra},
    }


@pytest.mark.asyncio
async def test_refund_completed_registra_el_resultado_sin_tocar_la_orden_ni_el_inventario(db, uow, clock, holds, handler):
    """
    GIVEN un refund REQUESTED de una orden FAILED_LATE_PAYMENT
    WHEN llega payments.refund.completed.v1, y luego se repite
    THEN el refund queda COMPLETED; la orden y el inventario no cambian; la repetición no hace nada
    """
    order, refund_id = await requested_refund(db, uow, clock, holds, handler)
    before_orders, before_seats, before_outbox = dict(db.orders), dict(db.seat_active), len(db.outbox)

    message = refund_event("completed", order, refund_id)
    assert await deliver(uow, handler, message) is True
    assert await deliver(uow, handler, message) is False
    await deliver(uow, handler, refund_event("completed", order, refund_id))  # otro message_id: refund ya resuelto

    assert db.refunds[refund_id].status == RefundStatus.COMPLETED
    assert db.orders[order.order_id].status == OrderStatus.FAILED_LATE_PAYMENT and db.orders[order.order_id] == before_orders[order.order_id]
    assert db.seat_active == before_seats and len(db.outbox) == before_outbox


@pytest.mark.asyncio
async def test_refund_failed_registra_el_motivo(db, uow, clock, holds, handler):
    """GIVEN un refund REQUESTED WHEN llega payments.refund.failed.v1 con motivo THEN queda FAILED con ese motivo y la orden intacta"""
    order, refund_id = await requested_refund(db, uow, clock, holds, handler)
    await deliver(uow, handler, refund_event("failed", order, refund_id, reason="PAYMENT_NOT_SUCCEEDED"))
    assert (db.refunds[refund_id].status, db.refunds[refund_id].reason) == (RefundStatus.FAILED, "PAYMENT_NOT_SUCCEEDED")
    assert db.orders[order.order_id].status == OrderStatus.FAILED_LATE_PAYMENT


@pytest.mark.asyncio
async def test_un_resultado_de_un_refund_desconocido_se_ignora(db, uow, clock, handler):
    """GIVEN un resultado de un refund que Ticketing no originó WHEN se procesa THEN no falla ni crea nada"""
    await deliver(uow, handler, refund_event("completed", type("O", (), {"order_id": OrderId.new()})(), uuid.uuid4()))
    assert db.refunds == {} and db.outbox == []

"""Tests unitarios del dominio puro de devoluciones, estados de orden/hold/ticket y auditoría (ADR 008 rev. 2)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from ticketing_app.domain.errors import InvalidTransition
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.ids import HoldId, OrderId, SeatId, UserId
from ticketing_app.domain.money import Money
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.refund import Refund, RefundKind, RefundStatus
from ticketing_app.domain.ticket import TicketStatus

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def test_refund_id_es_unico_por_intento():
    order = OrderId.new()
    user = UserId.new()
    event_id = uuid.uuid4()
    r1 = Refund.request_by_customer(
        order_id=order, payment_id="pay-1", user_id=user, event_id=event_id, reason="A", now=NOW
    )
    r2 = Refund.request_by_customer(
        order_id=order, payment_id="pay-1", user_id=user, event_id=event_id, reason="B", now=NOW
    )
    assert r1.refund_id != r2.refund_id
    assert r1.status == RefundStatus.REQUESTED
    assert r1.kind == RefundKind.CUSTOMER_REQUEST
    assert r1.version == 1


def test_transiciones_de_refund_cliente_aprobacion_y_cierre():
    admin = UserId.new()
    req = Refund.request_by_customer(
        order_id=OrderId.new(), payment_id="pay-1", user_id=UserId.new(), event_id=uuid.uuid4(), reason="No puedo ir", now=NOW
    )
    with pytest.raises(InvalidTransition):
        req.complete()

    approved = req.approve(admin, NOW + timedelta(minutes=5), note="OK")
    assert approved.status == RefundStatus.REFUND_IN_PROGRESS
    assert approved.version == 2
    assert approved.decided_by == admin
    assert approved.releases_inventory_on_completion is True

    done = approved.complete()
    assert done.status == RefundStatus.COMPLETED
    assert done.version == 3
    with pytest.raises(InvalidTransition):
        done.fail("X")


def test_transiciones_rechazo_y_fallo_definitivo():
    admin = UserId.new()
    req = Refund.request_by_customer(
        order_id=OrderId.new(), payment_id="pay-1", user_id=UserId.new(), event_id=uuid.uuid4(), reason="Motivo", now=NOW
    )
    rejected = req.reject(admin, NOW + timedelta(minutes=2), reason="Fuera de política")
    assert rejected.status == RefundStatus.REJECTED
    assert rejected.decision_note == "Fuera de política"
    with pytest.raises(InvalidTransition):
        rejected.approve(admin, NOW + timedelta(minutes=3))

    in_progress = req.approve(admin, NOW + timedelta(minutes=2))
    failed = in_progress.fail("PAYMENT_NOT_FOUND")
    assert failed.status == RefundStatus.FAILED
    assert failed.reason == "PAYMENT_NOT_FOUND"


def test_refund_automatico_nace_en_refund_in_progress():
    late = Refund.request(OrderId.new(), payment_id="pay-1", reason="FAILED_LATE_PAYMENT", now=NOW)
    assert late.status == RefundStatus.REFUND_IN_PROGRESS
    assert late.kind == RefundKind.LATE_PAYMENT
    assert late.releases_inventory_on_completion is False

    cancelled = Refund.request_automatic(
        order_id=OrderId.new(), payment_id="pay-2", reason="EVENT_CANCELLED", kind=RefundKind.EVENT_CANCELLED, now=NOW
    )
    assert cancelled.status == RefundStatus.REFUND_IN_PROGRESS
    assert cancelled.releases_inventory_on_completion is True


def test_promocion_en_cancelacion_de_evento():
    req = Refund.request_by_customer(
        order_id=OrderId.new(), payment_id="pay-1", user_id=UserId.new(), event_id=uuid.uuid4(), reason="Quiero", now=NOW
    )
    promoted = req.promote_on_event_cancelled(NOW + timedelta(minutes=1))
    assert promoted.status == RefundStatus.REFUND_IN_PROGRESS
    assert promoted.kind == RefundKind.EVENT_CANCELLED
    assert promoted.version == 2


def test_order_paid_transiciona_a_refunded_y_hold_sold_se_libera():
    seat = SeatId.new()
    hold = Hold.create(
        HoldId.new(), UserId.new(), uuid.uuid4(), (seat,), (), NOW, unit_prices={str(seat): 1000}, currency="ARS"
    )
    hold.mark_sold()
    hold.release_after_refund()
    assert hold.status == HoldStatus.RELEASED

    order = Order.create(OrderId.new(), hold.hold_id, hold.user_id, Money(1000, "ARS"))
    order.transition_to(OrderStatus.PAID)
    order.transition_to(OrderStatus.REFUNDED)
    assert order.status == OrderStatus.REFUNDED
    with pytest.raises(InvalidTransition):
        order.transition_to(OrderStatus.PAID)
    assert TicketStatus.REFUND_IN_PROGRESS == "REFUND_IN_PROGRESS"
    assert TicketStatus.REFUNDED == "REFUNDED"

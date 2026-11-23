"""Tarea 3.6: Refund con refund_id determinístico a partir de order_id (D10)."""

import uuid

import pytest

from app.domain.errors import InvalidTransition
from app.domain.ids import OrderId
from app.domain.refund import REFUND_NAMESPACE, Refund, RefundStatus, refund_id_for
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def test_refund_id_es_deterministico():
    """
    GIVEN la misma orden
    WHEN se calcula el refund_id dos veces (redelivery)
    THEN es el mismo, igual a uuid5(NAMESPACE, order_id); otra orden da otro id
    """
    order = OrderId.new()
    assert refund_id_for(order) == refund_id_for(order)
    assert refund_id_for(order) == uuid.uuid5(REFUND_NAMESPACE, str(order))
    assert refund_id_for(order) != refund_id_for(OrderId.new())


def test_refund_se_solicita_con_el_id_derivado():
    """
    GIVEN una orden y su pago
    WHEN se solicita el reembolso
    THEN queda REQUESTED con refund_id derivado de la orden
    """
    order = OrderId.new()
    refund = Refund.request(order, payment_id="pay-1", reason="FAILED_LATE_PAYMENT")
    assert refund.refund_id == refund_id_for(order)
    assert refund.status == RefundStatus.REQUESTED


def test_refund_registra_el_resultado_una_sola_vez():
    """
    GIVEN un refund REQUESTED
    WHEN se registra COMPLETED y luego se intenta FAILED
    THEN el primero se aplica y el segundo falla (estado final); el original no se muta
    """
    refund = Refund.request(OrderId.new(), payment_id="pay-1", reason="FAILED_LATE_PAYMENT")
    done = refund.complete()
    assert (done.status, refund.status) == (RefundStatus.COMPLETED, RefundStatus.REQUESTED)
    with pytest.raises(InvalidTransition):
        done.fail("X")
    assert refund.fail("PAYMENT_NOT_FOUND").status == RefundStatus.FAILED

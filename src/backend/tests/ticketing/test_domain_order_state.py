"""Tarea 3.3: máquina de estados de la orden (spec ticketing-orders-idempotency, D10)."""

from itertools import product

import pytest

from ticketing_app.domain.errors import InvalidTransition
from ticketing_app.domain.ids import HoldId, OrderId, UserId
from ticketing_app.domain.money import Money
from ticketing_app.domain.order import Order, OrderStatus, transition_order

S = OrderStatus
# Desde PENDING_PAYMENT (spec), pago tardío sobre EXPIRED (D10) y reembolso confirmado desde PAID (ADR 008 rev. 2).
VALID = {
    (S.PENDING_PAYMENT, S.PAID),
    (S.PENDING_PAYMENT, S.FAILED),
    (S.PENDING_PAYMENT, S.EXPIRED),
    (S.PENDING_PAYMENT, S.FAILED_LATE_PAYMENT),
    (S.EXPIRED, S.PAID),
    (S.EXPIRED, S.FAILED_LATE_PAYMENT),
    (S.PAID, S.REFUNDED),
}


@pytest.mark.parametrize(("current", "target"), sorted(VALID, key=str))
def test_transiciones_validas_de_orden(current, target):
    """
    GIVEN una orden en {current}
    WHEN se pide pasarla a {target}
    THEN la transición se acepta
    """
    assert transition_order(current, target) == target


@pytest.mark.parametrize(
    ("current", "target"), sorted(set(product(S, S)) - VALID, key=str)
)
def test_el_resto_de_transiciones_se_rechaza(current, target):
    """
    GIVEN una orden en {current} (estado final o transición no prevista)
    WHEN se pide pasarla a {target}
    THEN falla con InvalidTransition
    """
    with pytest.raises(InvalidTransition):
        transition_order(current, target)


def _order() -> Order:
    return Order.create(OrderId.new(), HoldId.new(), UserId.new(), Money(230000, "ARS"))


def test_orden_pagada_no_pasa_a_failed_y_sigue_paid():
    """
    GIVEN una orden PAID (escenario de la spec)
    WHEN se intenta pasarla a FAILED
    THEN la operación falla, la orden sigue PAID y su version no cambia
    """
    order = _order()
    order.transition_to(S.PAID)
    version = order.version
    with pytest.raises(InvalidTransition):
        order.transition_to(S.FAILED)
    assert order.status == S.PAID
    assert order.version == version

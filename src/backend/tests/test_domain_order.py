"""Tarea 3.5: agregado Order y decisión pura ante payments.payment.succeeded.v1 (tabla de D10)."""

import pytest

from app.domain.errors import InvalidTransition, UnhandledPaymentState
from app.domain.hold import HoldStatus
from app.domain.ids import HoldId, OrderId, UserId
from app.domain.money import Money
from app.domain.order import Order, OrderStatus, PaymentDecision, decide_on_payment_succeeded
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

S, H, D = OrderStatus, HoldStatus, PaymentDecision


def _order() -> Order:
    return Order.create(OrderId.new(), HoldId.new(), UserId.new(), Money(230000, "ARS"))


def test_orden_nueva_queda_pending_payment():
    """
    GIVEN un hold y un total
    WHEN se crea la orden
    THEN queda PENDING_PAYMENT, version 1, sin pago y con 0 intentos
    """
    order = _order()
    assert order.status == S.PENDING_PAYMENT
    assert (order.version, order.payment_attempts, order.payment_id) == (1, 0, None)


def test_registrar_pago_guarda_el_payment_id_y_sube_la_version():
    """
    GIVEN una orden PENDING_PAYMENT
    WHEN se registra el payment_id (y se repite el mismo)
    THEN queda guardado, la version sube una sola vez y otro payment_id distinto se rechaza
    """
    order = _order()
    order.register_payment("pay-1")
    order.register_payment("pay-1")
    assert (order.payment_id, order.version) == ("pay-1", 2)
    with pytest.raises(InvalidTransition):
        order.register_payment("pay-2")


def test_transicionar_incrementa_la_version():
    """
    GIVEN una orden PENDING_PAYMENT
    WHEN pasa a PAID
    THEN la version sube a 2
    """
    order = _order()
    order.transition_to(S.PAID)
    assert (order.status, order.version) == (S.PAID, 2)


# Una fila por cada caso de la tabla de D10 (y los estados no previstos).
@pytest.mark.parametrize(
    ("order_status", "hold_status", "recoverable", "decision"),
    [
        pytest.param(S.PENDING_PAYMENT, H.HELD, False, D.CONFIRM, id="PENDING+HELD→PAID"),
        pytest.param(S.PENDING_PAYMENT, H.HELD, True, D.CONFIRM, id="PENDING+HELD (aun vencido)→PAID"),
        pytest.param(S.EXPIRED, H.EXPIRED, True, D.REACQUIRE_AND_CONFIRM, id="EXPIRED+recuperable→readquirir"),
        pytest.param(S.EXPIRED, H.EXPIRED, False, D.FAIL_LATE_PAYMENT, id="EXPIRED+no recuperable→reembolso"),
        pytest.param(S.FAILED_LATE_PAYMENT, H.EXPIRED, True, D.IGNORE, id="FAILED_LATE_PAYMENT→ignorar"),
        pytest.param(S.PAID, H.SOLD, False, D.IGNORE, id="PAID→ignorar"),
    ],
)
def test_decision_ante_pago_exitoso(order_status, hold_status, recoverable, decision):
    """
    GIVEN el estado de la orden y del hold, y si el inventario es recuperable
    WHEN llega payments.payment.succeeded.v1
    THEN la decisión pura coincide con la fila de la tabla de D10
    """
    assert decide_on_payment_succeeded(order_status, hold_status, inventory_recoverable=recoverable) == decision


@pytest.mark.parametrize(
    ("order_status", "hold_status"),
    [(S.FAILED, H.RELEASED), (S.PENDING_PAYMENT, H.RELEASED), (S.PENDING_PAYMENT, H.EXPIRED)],
)
def test_combinaciones_no_previstas_no_se_deciden_en_silencio(order_status, hold_status):
    """
    GIVEN una combinación que D10 no contempla
    WHEN llega payments.payment.succeeded.v1
    THEN falla con UnhandledPaymentState (se revisa a mano, no se adivina)
    """
    with pytest.raises(UnhandledPaymentState):
        decide_on_payment_succeeded(order_status, hold_status, inventory_recoverable=False)

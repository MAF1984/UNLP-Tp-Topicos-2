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


# Una fila por cada caso de la tabla de D10.
@pytest.mark.parametrize(
    ("order_status", "hold_status", "recoverable", "matches", "decision"),
    [
        pytest.param(S.PENDING_PAYMENT, H.HELD, False, True, D.CONFIRM, id="PENDING+HELD→PAID"),
        pytest.param(S.PENDING_PAYMENT, H.HELD, True, True, D.CONFIRM, id="PENDING+HELD (aun vencido)→PAID"),
        pytest.param(S.EXPIRED, H.EXPIRED, True, True, D.REACQUIRE_AND_CONFIRM, id="EXPIRED+recuperable→readquirir"),
        pytest.param(S.EXPIRED, H.EXPIRED, False, True, D.FAIL_LATE_PAYMENT, id="EXPIRED+no recuperable→reembolso"),
        pytest.param(S.PAID, H.SOLD, False, True, D.IGNORE, id="PAID, mismo pago (redelivery)→ignorar"),
        pytest.param(S.PAID, H.SOLD, False, False, D.REFUND_ONLY, id="PAID, otro pago→solo reembolso"),
        pytest.param(S.FAILED, H.RELEASED, False, False, D.REFUND_ONLY, id="FAILED→solo reembolso"),
        pytest.param(S.FAILED, H.EXPIRED, True, True, D.REFUND_ONLY, id="FAILED (cualquier hold)→solo reembolso"),
        pytest.param(S.FAILED_LATE_PAYMENT, H.EXPIRED, True, True, D.REFUND_ONLY, id="FAILED_LATE_PAYMENT→reembolso idempotente"),
        pytest.param(S.FAILED_LATE_PAYMENT, H.EXPIRED, False, False, D.REFUND_ONLY, id="FAILED_LATE_PAYMENT, otro pago→reembolso"),
    ],
)
def test_decision_ante_pago_exitoso(order_status, hold_status, recoverable, matches, decision):
    """
    GIVEN el estado de la orden y del hold, si el inventario es recuperable y si el pago es el de la orden
    WHEN llega payments.payment.succeeded.v1
    THEN la decisión pura coincide con la fila de la tabla de D10 (en estado final: solo reembolso, nunca ignorar
         ni lanzar excepción, salvo la redelivery del propio pago de una orden PAID)
    """
    assert (
        decide_on_payment_succeeded(
            order_status, hold_status, inventory_recoverable=recoverable, payment_matches_order=matches
        )
        == decision
    )


@pytest.mark.parametrize(("order_status", "hold_status"), [(S.PENDING_PAYMENT, H.RELEASED), (S.PENDING_PAYMENT, H.EXPIRED)])
def test_orden_pendiente_con_hold_no_vigente_no_se_decide_en_silencio(order_status, hold_status):
    """
    GIVEN una orden PENDING_PAYMENT cuyo hold ya no está HELD (combinación que D10 no contempla)
    WHEN llega payments.payment.succeeded.v1
    THEN falla con UnhandledPaymentState (se revisa a mano, no se adivina)
    """
    with pytest.raises(UnhandledPaymentState):
        decide_on_payment_succeeded(
            order_status, hold_status, inventory_recoverable=False, payment_matches_order=True
        )


@pytest.mark.parametrize("status", [S.PAID, S.FAILED, S.FAILED_LATE_PAYMENT])
def test_en_estado_final_la_orden_no_cambia_ante_un_pago_exitoso(status):
    """
    GIVEN una orden en estado final
    WHEN se decide ante un pago exitoso de otro pago
    THEN la decisión es solo reembolso y la orden (estado y version) queda intacta
    """
    order = _order()
    order.status = status
    before = (order.status, order.version)
    decision = decide_on_payment_succeeded(
        order.status, H.RELEASED, inventory_recoverable=False, payment_matches_order=False
    )
    assert decision == D.REFUND_ONLY
    assert (order.status, order.version) == before


def test_fallar_una_orden_registra_el_motivo_y_el_detalle():
    """
    GIVEN una orden PENDING_PAYMENT
    WHEN se la falla con un motivo y un detalle
    THEN queda FAILED (final) con motivo y detalle, version +1, y ya no admite otro cambio
    """
    order = _order()
    order.fail("PAYMENTS_REJECTED", "422 IDEMPOTENCY_KEY_REUSED")
    assert (order.status, order.failure_reason, order.failure_detail, order.version) == (
        S.FAILED, "PAYMENTS_REJECTED", "422 IDEMPOTENCY_KEY_REUSED", 2)
    with pytest.raises(InvalidTransition):
        order.fail("OTRO")
    assert order.failure_reason == "PAYMENTS_REJECTED"

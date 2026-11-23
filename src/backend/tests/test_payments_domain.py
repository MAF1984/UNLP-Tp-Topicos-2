"""Tarea 8.2: máquina de estados de pago y entidad Refund (D11)."""

import uuid
from itertools import product

import pytest

from app.domain.errors import InvalidTransition
from app.domain.money import Money
from app.domain.payment import Payment, PaymentStatus, transition_payment
from app.domain.refund import Refund, RefundStatus
from tests.support_payments import only_payments

pytestmark = only_payments

S = PaymentStatus
VALID = {
    (S.PENDING, S.SUCCEEDED), (S.PENDING, S.FAILED), (S.PENDING, S.UNKNOWN),
    (S.UNKNOWN, S.SUCCEEDED), (S.UNKNOWN, S.FAILED),
    (S.SUCCEEDED, S.REFUNDED),
}


@pytest.mark.parametrize(("current", "target"), sorted(VALID, key=str))
def test_transiciones_validas(current, target):
    """GIVEN un pago en {current} WHEN pasa a {target} THEN se acepta (D11)"""
    assert transition_payment(current, target) == target


@pytest.mark.parametrize(("current", "target"), sorted(set(product(S, S)) - VALID, key=str))
def test_el_resto_se_rechaza(current, target):
    """GIVEN un pago en {current} WHEN se intenta pasar a {target} THEN falla con InvalidTransition"""
    with pytest.raises(InvalidTransition):
        transition_payment(current, target)


def make_payment() -> Payment:
    return Payment.create(order_id=uuid.uuid4(), amount=Money(4600, "ARS"), idempotency_key="k1", request_hash="h")


def test_pago_nuevo_y_ciclo_de_vida():
    """
    GIVEN un pago nuevo
    WHEN pasa a UNKNOWN y luego a SUCCEEDED con gateway_ref
    THEN nace PENDING en version 1, cada transición suma 1 y un final rechaza el resto
    """
    payment = make_payment()
    assert (payment.status, payment.version, payment.gateway_ref) == (S.PENDING, 1, None)
    payment.transition_to(S.UNKNOWN)
    payment.transition_to(S.SUCCEEDED, gateway_ref="gw-1")
    assert (payment.status, payment.version, payment.gateway_ref) == (S.SUCCEEDED, 3, "gw-1")
    with pytest.raises(InvalidTransition):
        payment.transition_to(S.FAILED)
    assert payment.version == 3


def test_el_importe_de_un_pago_debe_ser_positivo():
    """GIVEN un importe 0 WHEN se crea el pago THEN falla con ValueError"""
    with pytest.raises(ValueError):
        Payment.create(order_id=uuid.uuid4(), amount=Money(0, "ARS"), idempotency_key="k", request_hash="h")


def test_refund_resuelve_una_sola_vez():
    """
    GIVEN un refund REQUESTED
    WHEN se completa, o falla con motivo
    THEN queda COMPLETED o FAILED y un refund ya resuelto rechaza otro resultado
    """
    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=uuid.uuid4())
    assert refund.status == RefundStatus.REQUESTED
    done = refund.complete()
    assert done.status == RefundStatus.COMPLETED
    with pytest.raises(InvalidTransition):
        done.fail("PAYMENT_NOT_SUCCEEDED")
    failed = refund.fail("PAYMENT_NOT_FOUND")
    assert (failed.status, failed.reason) == (RefundStatus.FAILED, "PAYMENT_NOT_FOUND")

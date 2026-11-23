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
    GIVEN un refund PENDING
    WHEN se completa, o falla con motivo
    THEN queda COMPLETED o FAILED y un refund ya resuelto rechaza otro resultado
    """
    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=uuid.uuid4())
    assert refund.status == RefundStatus.PENDING
    done = refund.complete()
    assert done.status == RefundStatus.COMPLETED
    with pytest.raises(InvalidTransition):
        done.fail("PAYMENT_NOT_SUCCEEDED")
    failed = refund.fail("PAYMENT_NOT_FOUND")
    assert (failed.status, failed.reason) == (RefundStatus.FAILED, "PAYMENT_NOT_FOUND")


def test_el_refund_registra_intentos_fallidos_con_backoff_exponencial_y_techo():
    """
    GIVEN un refund PENDING y una política de base 30 s con techo de 300 s
    WHEN la pasarela falla 7 veces seguidas
    THEN los intentos suben de a uno y la espera hasta el próximo crece 30, 60, 120, 240 y se queda en el techo de 300 s
    """
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=uuid.uuid4())
    assert (refund.attempts, refund.next_attempt_at) == (0, None)
    delays = []
    for expected_attempt in range(1, 8):
        refund = refund.after_failed_attempt(now, base_s=30, cap_s=300)
        assert (refund.attempts, refund.status) == (expected_attempt, RefundStatus.PENDING)
        delays.append(refund.next_attempt_at - now)
    assert delays == [timedelta(seconds=s) for s in (30, 60, 120, 240, 300, 300, 300)]


def test_un_refund_ya_resuelto_no_registra_intentos():
    """GIVEN un refund COMPLETED WHEN se intenta registrar un intento fallido THEN falla con InvalidTransition"""
    from datetime import UTC, datetime

    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=uuid.uuid4()).complete()
    with pytest.raises(InvalidTransition):
        refund.after_failed_attempt(datetime(2026, 11, 23, tzinfo=UTC), base_s=30, cap_s=300)

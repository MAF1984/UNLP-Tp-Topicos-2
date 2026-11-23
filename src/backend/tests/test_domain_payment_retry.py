"""Tareas 10.3/10.4 (dominio): política pura del reintento acotado del inicio de pago (D7)."""

import random
from datetime import UTC, datetime, timedelta

from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def test_la_politica_tiene_los_valores_de_d7():
    """GIVEN la política de reintento WHEN se leen sus parámetros THEN: 4 intentos en total (inicial + 3), lease de 15 s, jitter ±25 %"""
    from app.domain.payment_retry import LEASE_SECONDS, MAX_ATTEMPTS, MAX_RETRIES

    assert (MAX_ATTEMPTS, MAX_RETRIES, LEASE_SECONDS) == (4, 3, 15)


def test_la_espera_tras_cada_intento_es_2_4_8_segundos_con_jitter_y_luego_no_hay_mas():
    """
    GIVEN los intentos fallidos 1 (el inicial), 2 y 3
    WHEN se calcula la espera hasta el siguiente
    THEN es 2 s, 4 s y 8 s con jitter de ±25 %; tras el 4.º intento no quedan reintentos (None)
    """
    from app.domain.payment_retry import retry_delay_s

    rng = random.Random(3)
    for attempts_made, nominal in [(1, 2.0), (2, 4.0), (3, 8.0)]:
        for _ in range(50):
            assert nominal * 0.75 <= retry_delay_s(attempts_made, rng) <= nominal * 1.25
    assert retry_delay_s(4, rng) is None and retry_delay_s(9, rng) is None
    assert retry_delay_s(2, random.Random(1)) != retry_delay_s(2, random.Random(2))


def test_una_orden_nueva_nace_sin_proximo_intento_y_se_programa_con_el_lease():
    """
    GIVEN una orden nueva
    WHEN el servicio le programa el intento inicial con el lease
    THEN next_payment_attempt_at = ahora + 15 s y payment_attempts = 1
    """
    from app.domain.ids import HoldId, OrderId, UserId
    from app.domain.money import Money
    from app.domain.order import Order
    from app.domain.payment_retry import LEASE_SECONDS

    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    order = Order.create(OrderId.new(), HoldId.new(), UserId.new(), Money(100, "ARS"))
    assert (order.next_payment_attempt_at, order.payment_attempts) == (None, 0)
    order.start_first_payment_attempt(now)
    assert order.payment_attempts == 1 and order.next_payment_attempt_at == now + timedelta(seconds=LEASE_SECONDS)

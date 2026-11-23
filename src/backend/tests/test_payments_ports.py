"""Tarea 8.3: puertos de Payments (D1, D11) como ABC."""

import inspect

import pytest

from app.application import ports
from tests.support_payments import only_payments

pytestmark = only_payments

PORTS = ["PaymentGatewayPort", "PaymentRepository", "RefundRepository", "WebhookEventRepository", "Outbox",
         "InboxGuard", "EventPublisher", "UnitOfWork", "Clock"]


@pytest.mark.parametrize("name", PORTS)
def test_cada_puerto_es_abc_y_no_se_instancia(name):
    """GIVEN el puerto {name} WHEN se intenta instanciar THEN falla con TypeError (es una ABC)"""
    port = getattr(ports, name)
    assert inspect.isabstract(port)
    with pytest.raises(TypeError):
        port()


def test_la_pasarela_expone_charge_lookup_y_refund():
    """GIVEN PaymentGatewayPort WHEN se inspecciona THEN declara charge, lookup y refund (todos asíncronos)"""
    assert {"charge", "lookup", "refund"} == set(ports.PaymentGatewayPort.__abstractmethods__)
    assert all(inspect.iscoroutinefunction(getattr(ports.PaymentGatewayPort, m)) for m in ("charge", "lookup", "refund"))

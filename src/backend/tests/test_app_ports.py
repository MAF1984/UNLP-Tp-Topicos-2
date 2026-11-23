"""Tarea 4.1: los puertos de D1 son ABC (no se pueden instanciar) y declaran los contratos acordados."""

import inspect

import pytest

from app.application import ports
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

PORT_NAMES = [
    "UnitOfWork",
    "InventoryStrategy",
    "SeatInventory",
    "ZoneInventory",
    "HoldRepository",
    "OrderRepository",
    "RefundRepository",
    "IdempotencyStore",
    "PaymentsClient",
    "IdentityPort",
    "Outbox",
    "InboxGuard",
    "Clock",
]


@pytest.mark.parametrize("name", PORT_NAMES)
def test_cada_puerto_es_abc_y_no_se_instancia(name):
    """
    GIVEN el puerto {name} declarado en application/ports.py
    WHEN se intenta instanciar directamente
    THEN falla con TypeError (es una ABC con métodos abstractos)
    """
    port = getattr(ports, name)
    assert inspect.isabstract(port)
    with pytest.raises(TypeError):
        port()


def test_payments_client_expone_la_interfaz_que_asumen_los_tests():
    """
    GIVEN el puerto PaymentsClient (acordado con los tests de 2.7 y 2.8)
    WHEN se inspeccionan sus métodos abstractos
    THEN declara create_payment(*, order_id, amount_minor, currency) y ensure_available() antes de persistir
    """
    assert {"create_payment", "ensure_available"} <= ports.PaymentsClient.__abstractmethods__
    params = inspect.signature(ports.PaymentsClient.create_payment).parameters
    assert [p for p in params if p != "self"] == ["order_id", "amount_minor", "currency"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for n, p in params.items() if n != "self")


def test_unit_of_work_expone_repositorios_outbox_e_inventario():
    """
    GIVEN el puerto UnitOfWork
    WHEN se inspeccionan sus atributos declarados
    THEN expone holds, orders, refunds, outbox, inbox, idempotency e inventory (D1)
    """
    declared = set(ports.UnitOfWork.__annotations__)
    assert {"holds", "orders", "refunds", "outbox", "inbox", "idempotency", "inventory"} <= declared
    assert {"commit", "rollback"} <= ports.UnitOfWork.__abstractmethods__

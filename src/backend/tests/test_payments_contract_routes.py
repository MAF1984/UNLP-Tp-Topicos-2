"""Tarea 11.2: Payments sirve exactamente las rutas y métodos de su OpenAPI."""

from tests.routes_contract import documented, served
from tests.support_payments import only_payments

pytestmark = only_payments


def test_payments_sirve_exactamente_las_rutas_de_su_contrato(make_app):
    """GIVEN el openapi.yaml de Payments y la app real WHEN se comparan rutas y métodos THEN son los mismos"""
    assert served(make_app()) == documented("payments")

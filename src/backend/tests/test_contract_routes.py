"""Tarea 11.2: Ticketing sirve exactamente las rutas y métodos de su OpenAPI."""

from tests.routes_contract import documented, served
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def test_ticketing_sirve_exactamente_las_rutas_de_su_contrato(make_app):
    """GIVEN el openapi.yaml de Ticketing y la app real WHEN se comparan rutas y métodos THEN son los mismos"""
    assert served(make_app()) == documented("ticketing")

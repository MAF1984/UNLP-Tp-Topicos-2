"""Tarea 11.2: Ticketing sirve exactamente las rutas y métodos de su OpenAPI."""

from tests.shared.routes_contract import documented, served


def test_ticketing_sirve_exactamente_las_rutas_de_su_contrato(make_app):
    """GIVEN el openapi.yaml de Ticketing y la app real WHEN se comparan rutas y métodos THEN son los mismos"""
    assert served(make_app()) == documented("ticketing")

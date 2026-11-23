"""Tarea 11.2: el Gateway solo expone rutas que existen en el contrato de Ticketing y ninguna de las internas de Payments."""

import pytest

from tests.routes_contract import BACKEND, documented, served
from tests.test_gateway_proxy import FakeUpstream, make_app

pytestmark = pytest.mark.skipif(
    not (BACKEND / "ticketing" / "openapi.yaml").exists() or not (BACKEND / "payments" / "openapi.yaml").exists(),
    reason="la imagen del Gateway no incluye los contratos de los otros servicios",
)


def test_las_rutas_del_gateway_existen_en_el_contrato_de_ticketing():
    """GIVEN las rutas de compra del Gateway WHEN se comparan con el OpenAPI de Ticketing THEN todas están documentadas"""
    gateway = {route for route in served(make_app(FakeUpstream())) if route[0] != "/health"}
    assert {("/holds", "post"), ("/holds/{}", "delete"), ("/orders", "post"), ("/orders/{}", "get")} == gateway
    assert gateway <= documented("ticketing")


def test_el_gateway_no_expone_las_rutas_internas_de_payments():
    """GIVEN el contrato de Payments (interno) WHEN se compara con lo que sirve el Gateway THEN no comparten ninguna ruta"""
    gateway_paths = {path for path, _ in served(make_app(FakeUpstream()))}
    assert not gateway_paths & {path for path, _ in documented("payments")}

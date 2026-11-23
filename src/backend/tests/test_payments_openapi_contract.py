"""Contrato OpenAPI de Payments (contract-first): válido y alineado con los códigos de error que la API emite."""

from pathlib import Path

import yaml
from openapi_spec_validator import validate

from app.infrastructure.api.errors import STATUS_BY_CODE
from tests.support_payments import only_payments

pytestmark = only_payments

SPEC = Path(__file__).resolve().parent.parent / "openapi.yaml"


def _spec() -> dict:
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


def test_el_contrato_es_openapi_valido():
    """GIVEN el openapi.yaml de Payments WHEN se valida con openapi-spec-validator THEN no hay errores"""
    validate(_spec())


def test_los_codigos_de_error_del_contrato_coinciden_con_los_de_la_api():
    """GIVEN el enum del schema Error y el mapeo código -> HTTP de la API WHEN se comparan THEN son los mismos"""
    declared = set(_spec()["components"]["schemas"]["Error"]["properties"]["code"]["enum"])
    assert declared == set(STATUS_BY_CODE)


def test_el_contrato_declara_las_rutas_de_d11():
    """GIVEN el contrato WHEN se listan sus rutas THEN están /payments, /payments/{id} y /webhooks/gateway"""
    assert {"/payments", "/payments/{payment_id}", "/webhooks/gateway"} <= set(_spec()["paths"])

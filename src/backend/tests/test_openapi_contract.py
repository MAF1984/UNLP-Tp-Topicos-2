"""Contrato OpenAPI de Ticketing (contract-first): válido y alineado con los códigos de error que la API emite."""

from pathlib import Path

import yaml
from openapi_spec_validator import validate

from app.infrastructure.api.errors import STATUS_BY_CODE
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

SPEC = Path(__file__).resolve().parent.parent / "openapi.yaml"


def _spec() -> dict:
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


def test_el_contrato_es_openapi_valido():
    """
    GIVEN el openapi.yaml de Ticketing
    WHEN se valida con openapi-spec-validator
    THEN no hay errores
    """
    validate(_spec())


def test_los_codigos_de_error_del_contrato_coinciden_con_los_de_la_api():
    """
    GIVEN el enum de códigos del schema Error y el mapeo código -> HTTP de la API
    WHEN se comparan
    THEN son exactamente los mismos (incluidos ZONE_NOT_FOUND, IF_MATCH_REQUIRED, VALIDATION_ERROR,
         UNAUTHENTICATED y FORBIDDEN)
    """
    declared = set(_spec()["components"]["schemas"]["Error"]["properties"]["code"]["enum"])
    assert declared == set(STATUS_BY_CODE)

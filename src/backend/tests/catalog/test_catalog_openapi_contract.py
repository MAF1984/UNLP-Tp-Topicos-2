"""El contrato docs/api/catalog.openapi.yaml coincide con las rutas y los parámetros de la app."""

from pathlib import Path

import pytest
import yaml
from catalog_app.main import create_app

CONTRACT = Path("docs/api/catalog.openapi.yaml")
_METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture(scope="module")
def documented() -> dict:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def generated() -> dict:
    return create_app().openapi()


def _operations(spec: dict) -> set[tuple[str, str]]:
    return {(path, method) for path, item in spec["paths"].items() for method in item if method in _METHODS}


def test_las_rutas_documentadas_son_exactamente_las_de_la_app(documented, generated):
    assert _operations(documented) == _operations(generated)


def test_los_parametros_de_la_busqueda_coinciden(documented, generated):
    def params(spec: dict) -> dict[str, bool]:
        return {p["name"]: p.get("required", False) for p in spec["paths"]["/events/search"]["get"]["parameters"]}

    assert params(documented) == params(generated)
    assert {"q", "category", "city", "from", "to", "min_price_cents", "max_price_cents", "organizer",
            "participant", "sort", "page", "page_size"} == set(params(documented))


def test_la_busqueda_documenta_x_cache_y_el_error_de_validacion(documented):
    responses = documented["paths"]["/events/search"]["get"]["responses"]

    assert responses["200"]["headers"]["X-Cache"]
    assert "422" in responses

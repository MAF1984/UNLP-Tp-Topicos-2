"""docs/api/waiting-room.openapi.yaml coincide con las rutas, parámetros y esquemas de la aplicación."""

from pathlib import Path

import pytest
import yaml

from waiting_room_app.infrastructure.security.admission_tokens import AdmissionTokenSigner
from waiting_room_app.main import create_app

CONTRACT = Path("docs/api/waiting-room.openapi.yaml")
_METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture(scope="module")
def documented() -> dict:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def generated() -> dict:
    return create_app(signer=AdmissionTokenSigner(allow_ephemeral=True), enable_lifespan=False).openapi()


def _operations(spec: dict) -> set[tuple[str, str]]:
    return {(path, method) for path, item in spec["paths"].items() for method in item if method in _METHODS}


def test_las_rutas_documentadas_son_las_de_la_app(documented, generated):
    assert _operations(documented) == _operations(generated)


def test_la_respuesta_de_posicion_documenta_los_mismos_campos(documented, generated):
    doc = set(documented["components"]["schemas"]["PositionResponse"]["properties"])
    app = set(generated["components"]["schemas"]["PositionResponse"]["properties"])

    assert doc == app == {"status", "position", "ahead", "poll_after_ms", "admission_token", "expires_at"}


def test_cada_ruta_de_la_cola_documenta_sus_errores_de_negocio(documented):
    paths = documented["paths"]
    codes = {
        (path, method): set(item["responses"])
        for path in paths
        if path.startswith("/waiting-room")
        for method, item in paths[path].items()
    }

    assert {"200", "401", "403", "404", "409", "503"} <= codes[("/waiting-room/events/{event_id}/join", "post")]
    assert {"200", "401", "403", "404", "429", "503"} <= codes[("/waiting-room/events/{event_id}/position", "get")]
    assert "204" in codes[("/waiting-room/events/{event_id}/position", "delete")]
    assert documented["components"]["responses"]["TooManyRequests"]["headers"]["Retry-After"]

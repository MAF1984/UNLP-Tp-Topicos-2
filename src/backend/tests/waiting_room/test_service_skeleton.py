"""Esqueleto del servicio Waiting Room (ADR 001, 003): arranca, es hexagonal y está cableado en el repositorio."""

import tomllib
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).resolve().parents[4]


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_el_paquete_tiene_las_tres_capas_hexagonales():
    package = ROOT / "src/backend/waiting_room/waiting_room_app"

    for layer in ("domain", "application", "infrastructure"):
        assert (package / layer / "__init__.py").is_file(), layer
    assert (ROOT / "src/backend/waiting_room/Dockerfile").is_file()
    assert (ROOT / "src/backend/waiting_room/requirements.txt").is_file()


def test_pyproject_declara_los_contratos_de_arquitectura_del_servicio():
    config = _pyproject()
    importlinter = config["tool"]["importlinter"]
    contracts = {c["name"]: c for c in importlinter["contracts"]}

    assert "waiting_room_app" in importlinter["root_packages"]
    domain = contracts["Waiting Room domain sin dependencias de frameworks"]
    application = contracts["Waiting Room application sin dependencias de infrastructure"]
    assert domain["source_modules"] == ["waiting_room_app.domain"]
    assert {"fastapi", "redis", "jwt", "aio_pika"} <= set(domain["forbidden_modules"])
    assert "waiting_room_app.infrastructure" in application["forbidden_modules"]
    independence = contracts["Aislamiento entre microservicios (ADR 001)"]
    assert "waiting_room_app" in independence["modules"]
    assert "src/backend/waiting_room" in config["tool"]["pytest"]["ini_options"]["pythonpath"]


@pytest.mark.asyncio
async def test_el_servicio_responde_health():
    from waiting_room_app.infrastructure.security.admission_tokens import AdmissionTokenSigner
    from waiting_room_app.main import create_app

    async with AsyncClient(
        transport=ASGITransport(app=create_app(signer=AdmissionTokenSigner(allow_ephemeral=True))), base_url="http://wr"
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200 and response.json()["service"] == "waiting-room"

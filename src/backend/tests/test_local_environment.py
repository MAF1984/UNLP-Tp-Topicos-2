"""Arranque reproducible del entorno local (change 05-docker-reproducible, spec local-environment)."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

# Dentro de las imágenes de los servicios solo se montan los tests, no el repo completo.
pytestmark = pytest.mark.skipif(not (ROOT / "docker-compose.yml").is_file(), reason="requiere el repositorio completo")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("service", ["ticketing", "payments"])
def test_service_migrates_before_serving(service: str) -> None:
    """GIVEN una base vacía WHEN arranca el servicio THEN migra antes de atender y no atiende si la migración falla."""
    cmd = [line for line in _read(f"src/backend/{service}/Dockerfile").splitlines() if line.startswith("CMD")]

    assert len(cmd) == 1
    assert f'alembic upgrade head && exec python -m uvicorn {service}_app.main:app' in cmd[0]


def test_e2e_script_needs_no_preparation() -> None:
    """GIVEN volúmenes nuevos WHEN se ejecuta el E2E THEN no pide variables, espera a los servicios y no migra a mano."""
    script = _read("scripts/e2e_checkout.sh")

    assert "export COMPOSE_PROGRESS=plain" in script
    assert "docker compose up -d --build --wait" in script
    assert "alembic upgrade head" not in script


@pytest.mark.parametrize("name", ["setup.sh", "setup.bat", "reset.sh", "reset.bat"])
def test_startup_and_reset_scripts_exist(name: str) -> None:
    """GIVEN el repositorio WHEN un tercero busca cómo arrancar o resetear THEN hay script para cada plataforma."""
    script = _read(f"scripts/{name}")

    assert "docker info" in script
    assert ("up -d --build --wait" if name.startswith("setup") else "down -v") in script
    assert ".env" not in script


def test_line_endings_are_fixed() -> None:
    """GIVEN un checkout en Windows WHEN se clona THEN los .sh conservan LF y los .bat usan CRLF."""
    rules = _read(".gitattributes").split("\n")

    assert "*.sh text eol=lf" in rules
    assert "*.bat text eol=crlf" in rules

"""Lanzador y perfil de Compose de la prueba de estrés (change 14-stress-test-rnf, tareas 3.1 y 3.2)."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
LAUNCHER = ROOT / "scripts/stress.sh"

pytestmark = pytest.mark.skipif(not (ROOT / "docker-compose.yml").is_file(), reason="requiere el repositorio completo")


def _compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _launcher(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("STRESS_")}
    return subprocess.run(
        ["bash", str(LAUNCHER), *args], env={**clean, **env}, capture_output=True, text=True, check=False, timeout=30
    )


def _config(*args: str, **env: str) -> dict[str, str]:
    result = _launcher("--print-config", *args, **env)
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


# ------------------------------------------------------------------------------------------- perfil de Compose (3.1)
def test_la_herramienta_de_carga_vive_en_un_perfil_propio_y_no_arranca_con_el_stack_normal() -> None:
    """GIVEN docker-compose.yml WHEN se levanta sin perfiles THEN k6 no se inicia (solo con --profile stress)."""
    service = _compose()["services"]["k6"]

    assert service["profiles"] == ["stress"]
    default_services = [name for name, svc in _compose()["services"].items() if not svc.get("profiles")]
    assert "k6" not in default_services and len(default_services) > 5


def test_k6_usa_una_version_fija_la_red_del_stack_y_monta_los_escenarios() -> None:
    service = _compose()["services"]["k6"]

    assert re.fullmatch(r"grafana/k6:\d+\.\d+\.\d+", service["image"]), "la imagen debe fijar una versión exacta"
    assert "ticketera-network" in service["networks"]
    assert "./scripts/stress:/scripts:ro" in service["volumes"]
    assert "./scripts/stress/results:/results" in service["volumes"]
    assert "depends_on" not in service, "el lanzador es quien se asegura de que el stack esté sano"


def test_los_resultados_de_las_corridas_no_se_versionan() -> None:
    ignore = (ROOT / "scripts/stress/results/.gitignore").read_text(encoding="utf-8").splitlines()

    assert "*" in ignore and "!.gitignore" in ignore


# ------------------------------------------------------------------------------------------- lanzador (3.2)
def test_el_lanzador_existe_con_su_equivalente_para_windows_y_tiene_sintaxis_valida() -> None:
    assert LAUNCHER.is_file() and (ROOT / "scripts/stress.bat").is_file()
    result = subprocess.run(["bash", "-n", str(LAUNCHER)], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


def test_sin_parametros_usa_la_escala_reducida_y_los_escenarios_disponibles() -> None:
    config = _config()

    assert config["STRESS_PRESET"] == "reducido"
    assert config["STRESS_USERS"] == "1000"
    assert config["STRESS_DURATION"] == "2m"
    assert config["STRESS_RESISTANCE"] == "5m"
    assert config["STRESS_CATALOG_SIZE"] == "2000"
    assert config["STRESS_SCENARIOS"] == "apertura contencion lectura caos resistencia"


def test_la_escala_completa_solo_se_usa_si_se_pide_de_forma_explicita() -> None:
    config = _config("--full")

    assert config["STRESS_PRESET"] == "completo"
    assert config["STRESS_USERS"] == "10000"
    assert config["STRESS_RESISTANCE"] == "30m"


def test_los_parametros_de_entorno_pisan_el_preajuste_y_se_informan() -> None:
    config = _config(STRESS_USERS="250", STRESS_DURATION="45s")

    assert config["STRESS_USERS"] == "250" and config["STRESS_DURATION"] == "45s"
    assert config["STRESS_PRESET"] == "reducido"


def test_se_puede_elegir_un_escenario() -> None:
    assert _config("lectura")["STRESS_SCENARIOS"] == "lectura"


def test_un_escenario_desconocido_se_rechaza_sin_tocar_docker_y_lista_los_validos() -> None:
    result = _launcher("nada")

    assert result.returncode == 2
    for name in ("apertura", "contencion", "lectura", "caos", "resistencia"):
        assert name in result.stderr


def test_la_ayuda_describe_los_escenarios_y_la_escala_completa() -> None:
    result = _launcher("--help")

    assert result.returncode == 0
    for word in ("apertura", "contencion", "lectura", "caos", "resistencia", "--full", "STRESS_USERS", "STRESS_DURATION"):
        assert word in result.stdout

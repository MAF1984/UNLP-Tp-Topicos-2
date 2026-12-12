"""Contratos de infraestructura del stack de observabilidad (change 09-observability-logs-dashboard, ADR 013)."""

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(not (ROOT / "docker-compose.yml").is_file(), reason="requiere el repositorio completo")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _compose_service(name: str) -> str:
    return _read("docker-compose.yml").split(f"\n  {name}:\n", 1)[1].split("\n  # ===", 1)[0]


def test_observability_config_files_exist_and_are_valid() -> None:
    """GIVEN el repositorio WHEN se revisa docker/observability THEN existen y son válidos Loki, Alloy, Prometheus y Grafana."""
    loki_cfg = yaml.safe_load(_read("docker/observability/loki/loki-config.yaml"))
    prom_cfg = yaml.safe_load(_read("docker/observability/prometheus/prometheus.yml"))
    ds_cfg = yaml.safe_load(_read("docker/observability/grafana/provisioning/datasources/datasources.yml"))
    dash_prov = yaml.safe_load(_read("docker/observability/grafana/provisioning/dashboards/dashboards.yml"))
    alloy_cfg = _read("docker/observability/alloy/config.alloy")

    assert loki_cfg["auth_enabled"] is False
    scrape_jobs = {job["job_name"]: job for job in prom_cfg["scrape_configs"]}
    for svc in ("gateway", "identity", "catalog", "ticketing", "payments", "web"):
        assert svc in scrape_jobs

    ds_names = {ds["name"] for ds in ds_cfg["datasources"]}
    assert {"Prometheus", "Loki"}.issubset(ds_names)
    assert dash_prov["providers"]
    assert "byteticket-tp2" in alloy_cfg
    assert "loki:3100" in alloy_cfg

    for dash_file in ("byteticket-http-metrics.json", "byteticket-trace-logs.json"):
        dash = json.loads(_read(f"docker/observability/grafana/provisioning/dashboards/{dash_file}"))
        assert dash["panels"]


def test_compose_defines_observability_services_active_by_default() -> None:
    """GIVEN docker-compose.yml WHEN se levanta el stack normal THEN loki, alloy, prometheus y grafana están activos por defecto."""
    for svc in ("loki", "alloy", "prometheus", "grafana"):
        block = _compose_service(svc)
        assert "profiles:" not in block

    grafana = _compose_service("grafana")
    assert "GF_AUTH_ANONYMOUS_ENABLED" in grafana
    assert ":3000" in grafana

    compose = _read("docker-compose.yml")
    for vol in ("loki_data:", "prometheus_data:", "grafana_data:"):
        assert vol in compose


@pytest.mark.parametrize("name", ["setup.sh", "setup.bat"])
def test_setup_scripts_inform_grafana_url(name: str) -> None:
    """GIVEN los scripts de arranque WHEN terminan con éxito THEN informan también la URL de Grafana (:3000)."""
    script = _read(f"scripts/{name}")
    assert "3000" in script


@pytest.mark.parametrize("name", ["test.sh", "test.bat"])
def test_test_scripts_do_not_start_observability(name: str) -> None:
    """GIVEN los scripts de pruebas locales WHEN se ejecutan THEN no levantan loki, alloy, prometheus ni grafana."""
    script = _read(f"scripts/{name}")
    for svc in ("loki", "alloy", "prometheus", "grafana"):
        assert svc not in script

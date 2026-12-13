"""Observabilidad para la prueba de estrés (change 14-stress-test-rnf, ADR 012 y ADR 013)."""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
DASHBOARDS = "docker/observability/grafana/provisioning/dashboards"

pytestmark = pytest.mark.skipif(not (ROOT / "docker-compose.yml").is_file(), reason="requiere el repositorio completo")

# Métricas que existen hoy en los servicios (no se inventan métricas para el tablero).
KNOWN_METRICS = {
    "http_requests_total",
    "http_server_duration_seconds_bucket",
    "http_auth_duration_seconds_bucket",
    "cache_requests_total",
    "waiting_room_queue_length",
    "waiting_room_active",
    "waiting_room_admitted_total",
}
METRIC_NAME = re.compile(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _dashboard(file_name: str) -> dict:
    return json.loads(_read(f"{DASHBOARDS}/{file_name}"))


def _exprs(panel: dict) -> list[str]:
    return [target.get("expr", "") for target in panel.get("targets", [])]


def test_prometheus_scrapea_la_sala_de_espera() -> None:
    """GIVEN prometheus.yml WHEN se listan los jobs THEN waiting-room apunta al puerto de métricas del servicio."""
    prom = yaml.safe_load(_read("docker/observability/prometheus/prometheus.yml"))
    jobs = {job["job_name"]: job for job in prom["scrape_configs"]}

    assert "waiting-room" in jobs
    assert jobs["waiting-room"]["static_configs"][0]["targets"] == ["waiting-room:8004"]


def test_la_sala_de_espera_expone_las_metricas_que_el_tablero_consulta() -> None:
    """GIVEN el servicio waiting-room WHEN se revisa su código THEN define las tres métricas de la cola."""
    source = _read("src/backend/waiting_room/waiting_room_app/infrastructure/metrics.py")

    for metric in ("waiting_room_queue_length", "waiting_room_active", "waiting_room_admitted_total"):
        assert metric in source


def test_existe_el_tablero_de_la_prueba_de_estres_con_sus_paneles_minimos() -> None:
    """GIVEN el aprovisionamiento de Grafana WHEN se lista el tablero THEN trae los paneles mínimos de la prueba."""
    dash = _dashboard("byteticket-stress-test-rnf.json")

    assert dash["title"] == "ByteTicket — Stress test RNF"
    assert dash["uid"] == "byteticket-stress-test-rnf"
    titles = " | ".join(panel["title"].lower() for panel in dash["panels"])
    for expected in ("p95", "5xx", "hit ratio", "longitud de la cola", "compradores activos", "admisiones por segundo"):
        assert expected in titles, f"falta un panel de «{expected}»"


def test_todos_los_paneles_del_tablero_consultan_metricas_que_existen() -> None:
    """GIVEN el tablero de la prueba WHEN se leen sus consultas THEN solo usan métricas que emiten los servicios."""
    dash = _dashboard("byteticket-stress-test-rnf.json")

    for panel in dash["panels"]:
        exprs = _exprs(panel)
        assert exprs, f"el panel «{panel['title']}» no tiene consultas"
        for expr in exprs:
            used = {name for name in METRIC_NAME.findall(expr) if name.startswith(("http_", "cache_", "waiting_room_"))}
            assert used, f"el panel «{panel['title']}» no consulta ninguna métrica conocida: {expr}"
            assert used <= KNOWN_METRICS, f"métrica inexistente en «{panel['title']}»: {used - KNOWN_METRICS}"


def test_el_panel_del_gateway_convierte_ambas_series_a_milisegundos() -> None:
    """GIVEN el tablero HTTP WHEN se inspecciona «Gateway: duration_ms vs auth_ms» THEN ambas series multiplican por 1000."""
    dash = _dashboard("byteticket-http-metrics.json")
    panel = next(p for p in dash["panels"] if p["title"].startswith("Gateway: duration_ms vs auth_ms"))

    exprs = _exprs(panel)
    assert len(exprs) == 2
    for expr in exprs:
        assert re.search(r"\*\s*1000\b", expr), f"falta el factor 1000: {expr}"
        assert not re.search(r"\*\s*100\b(?!0)", expr), f"factor 100 incorrecto: {expr}"


def test_compose_monta_el_tablero_de_la_prueba_en_grafana() -> None:
    """GIVEN docker-compose.yml WHEN se revisa el servicio grafana THEN monta el tablero (cada JSON se monta por separado)."""
    compose = _read("docker-compose.yml")
    grafana = compose.split("\n  grafana:\n", 1)[1].split("\n  # ===", 1)[0]

    assert f"{DASHBOARDS}/byteticket-stress-test-rnf.json:/etc/grafana/dashboards/byteticket-stress-test-rnf.json:ro" in grafana

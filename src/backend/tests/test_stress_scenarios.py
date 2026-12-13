"""Escenarios de apertura y de lectura de la prueba de estrés (change 14-stress-test-rnf, tareas 4.1 y 4.3)."""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
STRESS = ROOT / "scripts/stress"

pytestmark = pytest.mark.skipif(not (ROOT / "docker-compose.yml").is_file(), reason="requiere el repositorio completo")


def _fifo_module():
    spec = importlib.util.spec_from_file_location("fifo_check", STRESS / "fifo_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _line(index: int, joined_ms: int, cycle: str) -> str:
    """Una línea tal como la escribe `k6 --console-output` para console.log('FIFO ' + JSON)."""
    payload = json.dumps({"i": index, "joined_ms": joined_ms, "cycle": cycle}).replace('"', '\\"')
    return f'time="2026-12-13T16:34:08Z" level=info msg="FIFO {payload}"'


def _run_cli(tmp_path: Path, lines: list[str]) -> subprocess.CompletedProcess[str]:
    log = tmp_path / "apertura.console.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(STRESS / "fifo_check.py"), str(log)], capture_output=True, text=True, check=False
    )


# ------------------------------------------------------------------------------------- orden FIFO de la admisión
def test_el_formato_de_consola_de_k6_se_interpreta() -> None:
    records = _fifo_module().parse_records([_line(7, 1_000, "2026-12-13T16:35:00Z"), "time=... msg=\"otra cosa\""])

    assert records == [{"i": 7, "joined_ms": 1_000, "cycle": "2026-12-13T16:35:00Z"}]


def test_la_admision_en_orden_de_llegada_no_tiene_inversiones() -> None:
    records = [
        {"i": i, "joined_ms": 1_000 + i * 10, "cycle": f"2026-12-13T16:35:{cycle:02d}Z"}
        for cycle, group in enumerate(range(0, 30, 10))
        for i in range(group, group + 10)
    ]

    assert _fifo_module().count_inversions(records) == 0


def test_quien_entra_despues_y_se_admite_antes_es_una_inversion() -> None:
    records = [
        {"i": 0, "joined_ms": 1_000, "cycle": "2026-12-13T16:35:02Z"},  # entró primero y se admite en el 2.º ciclo
        {"i": 1, "joined_ms": 9_000, "cycle": "2026-12-13T16:35:01Z"},  # entró 8 s después y se admite en el 1.º
    ]

    assert _fifo_module().count_inversions(records) == 1


def test_una_diferencia_menor_a_la_tolerancia_no_cuenta_como_inversion() -> None:
    """Las entradas simultáneas compiten por la cola: se toleran 0,5 s como en waiting_room_smoke.py."""
    records = [
        {"i": 0, "joined_ms": 1_300, "cycle": "2026-12-13T16:35:02Z"},
        {"i": 1, "joined_ms": 1_000, "cycle": "2026-12-13T16:35:01Z"},
    ]

    assert _fifo_module().count_inversions(records) == 0


def test_el_comando_sale_con_0_si_no_hay_inversiones(tmp_path: Path) -> None:
    result = _run_cli(tmp_path, [_line(0, 1_000, "2026-12-13T16:35:01Z"), _line(1, 2_000, "2026-12-13T16:35:02Z")])

    assert result.returncode == 0 and "0 inversiones" in result.stdout


def test_el_comando_sale_con_1_si_hay_inversiones_y_las_informa(tmp_path: Path) -> None:
    result = _run_cli(tmp_path, [_line(0, 1_000, "2026-12-13T16:35:02Z"), _line(1, 9_000, "2026-12-13T16:35:01Z")])

    assert result.returncode == 1 and "1 inversiones" in result.stdout


def test_si_no_se_admitio_a_nadie_el_chequeo_falla_en_lugar_de_pasar_en_vacio(tmp_path: Path) -> None:
    result = _run_cli(tmp_path, ['time="..." level=info msg="nada que ver"'])

    assert result.returncode == 1 and "no hay admisiones" in result.stdout


# ------------------------------------------------------------------------------------- umbrales del ADR 012
def _read(name: str) -> str:
    return (STRESS / name).read_text(encoding="utf-8")


def test_la_apertura_exige_los_umbrales_del_adr_012() -> None:
    """Guarda: aflojar un umbral exige cambiarlo a propósito (y justificarlo en el ADR 012), no por accidente."""
    source = _read("apertura.js")

    assert "p(95)<400" in source and "p(99)<1000" in source  # POST /holds del evento sin cola
    assert "rate<0.01" in source  # 5xx menos del 1 %
    for rule in ("control_denied", "admitted", "wr_active", "wr_admit_rate_10s", "wr_admit_rate_mean"):
        assert rule in source, f"falta el umbral de {rule}"
    assert "ADMISSION_REQUIRED" in source and "403" in source


def test_la_lectura_exige_los_umbrales_del_adr_012() -> None:
    source = _read("lectura.js")

    assert "p(95)<200" in source  # detalle de evento con caché
    assert "p(95)<500" in source  # búsqueda
    assert "cache_hit_ratio_pct" in source and "min>=90" in source
    assert "BYPASS" in source  # con la caché detenida


def test_los_escenarios_leen_el_estado_de_la_preparacion_y_rechazan_tokens_vencidos() -> None:
    for name in ("apertura.js", "contencion.js", "lectura.js", "caos.js"):
        source = _read(name)
        assert "/results/state.json" in source
        assert "created_at" in source, f"{name} debe comprobar la edad de los tokens (duran 15 minutos)"


def test_la_contencion_exige_los_conteos_exactos_de_asiento_y_zona() -> None:
    source = _read("contencion.js")

    assert "SEAT_UNAVAILABLE" in source and "ZONE_SOLD_OUT" in source
    assert "seat_won: ['count==1']" in source
    assert "seat_unavailable:" in source and "SEAT_CLIENTS = 100" in source
    assert "ZONE_CLIENTS = 200" in source and "ZONE_CAPACITY = 50" in source
    assert "http_req_failed: ['rate==0']" in source


def test_el_caos_verifica_bypass_circuit_breaker_idempotencia_y_recuperacion() -> None:
    source = _read("caos.js")

    assert "BYPASS" in source
    assert "PAYMENTS_UNAVAILABLE" in source and "Retry-After" in source
    assert "chaos_idempotency_preserved" in source and "chaos_recovery_ok" in source


def test_la_resistencia_exige_umbrales_adr_012_refresco_de_token_y_ventanas() -> None:
    source = _read("resistencia.js")

    assert "p(95)<400" in source and "p(99)<1000" in source
    assert "rate<0.01" in source
    assert "/auth/refresh" in source
    assert "'WIN '" in source


# ------------------------------------------------------------------------------------- ventanas de 5 min (resistencia)
def _win_line(window: int, total: int, err5xx: int) -> str:
    payload = json.dumps({"w": window, "total": total, "err5xx": err5xx}).replace('"', '\\"')
    return f'time="2026-12-13T17:00:00Z" level=info msg="WIN {payload}"'


def _run_window_cli(tmp_path: Path, lines: list[str]) -> subprocess.CompletedProcess[str]:
    log = tmp_path / "resistencia.console.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(STRESS / "window_check.py"), str(log)], capture_output=True, text=True, check=False
    )


def test_ventanas_de_5_minutos_pasan_cuando_ninguna_supera_el_1_por_ciento(tmp_path: Path) -> None:
    result = _run_window_cli(
        tmp_path,
        [
            _win_line(0, 200, 1),  # 0.50 %
            _win_line(0, 100, 0),  # acumulado ventana 0: 1/300 = 0.33 %
            _win_line(1, 500, 5),  # 1.00 % (en el límite)
        ],
    )

    assert result.returncode == 0
    assert "Ventana [0-5m]: pasa" in result.stdout
    assert "Ventana [5-10m]: pasa" in result.stdout


def test_una_ventana_con_mas_del_1_por_ciento_de_5xx_marca_falla_y_sale_con_1(tmp_path: Path) -> None:
    result = _run_window_cli(
        tmp_path,
        [
            _win_line(0, 500, 0),  # 0.00 % -> pasa
            _win_line(1, 100, 2),  # 2.00 % -> falla
        ],
    )

    assert result.returncode == 1
    assert "Ventana [0-5m]: pasa" in result.stdout
    assert "Ventana [5-10m]: falla" in result.stdout


def test_sin_registros_en_el_log_el_chequeo_de_ventanas_falla(tmp_path: Path) -> None:
    result = _run_window_cli(tmp_path, ['time="..." level=info msg="sin datos"'])

    assert result.returncode == 1 and "no hay solicitudes" in result.stdout


def test_el_lanzador_informa_la_tasa_de_lectura_de_cada_escala() -> None:
    def config(*args: str) -> dict[str, str]:
        out = subprocess.run(
            ["bash", str(ROOT / "scripts/stress.sh"), "--print-config", *args], capture_output=True, text=True, check=True
        ).stdout
        return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

    assert config()["STRESS_READ_RATE"] == "200"
    assert config("--full")["STRESS_READ_RATE"] == "1000"
    assert re.fullmatch(r"\d+", config()["STRESS_SEARCH_RATE"])

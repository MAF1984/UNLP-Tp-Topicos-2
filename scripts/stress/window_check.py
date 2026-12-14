#!/usr/bin/env python3
"""Verifica las ventanas de 5 minutos de 5xx tras el escenario de resistencia (change 14-stress-test-rnf, tarea 4.5).

`resistencia.js` escribe con `console.log` líneas `WIN {"w", "total", "err5xx"}` donde `w` es el índice de ventana de
5 minutos (0 = [0-5m], 1 = [5-10m], ...). Este script agrega todas las líneas por ventana, imprime el resumen por
ventana indicando "pasa" o "falla" contra el límite del 1 % de 5xx (ADR 012) y sale con 0 solo si hay datos y ninguna
ventana supera el límite.

Uso: window_check.py <resistencia.console.log> [max_error_rate]
Solo biblioteca estándar.
"""

import json
import re
import sys
from collections.abc import Iterable

DEFAULT_MAX_RATE = 0.01  # 1 % de 5xx por ventana de 5 minutos (ADR 012, D4)
WINDOW_MINUTES = 5
LINE = re.compile(r'msg="WIN (.*)"\s*$')


def parse_windows(lines: Iterable[str]) -> dict[int, tuple[int, int]]:
    """Agrega (total, err5xx) por índice de ventana a partir del console log de k6."""
    totals: dict[int, list[int]] = {}
    for line in lines:
        match = LINE.search(line)
        if not match:
            continue
        try:
            record = json.loads(json.loads('"' + match.group(1) + '"'))
            w = int(record["w"])
            total = int(record["total"])
            err5xx = int(record["err5xx"])
        except (ValueError, KeyError, TypeError):
            continue
        acc = totals.setdefault(w, [0, 0])
        acc[0] += total
        acc[1] += err5xx
    return {w: (pair[0], pair[1]) for w, pair in sorted(totals.items())}


def evaluate_windows(windows: dict[int, tuple[int, int]], max_rate: float = DEFAULT_MAX_RATE) -> list[dict]:
    """Evalúa cada ventana contra `max_rate` y devuelve [{window, label, total, err5xx, rate, passed}]."""
    results = []
    for w, (total, err5xx) in sorted(windows.items()):
        rate = (err5xx / total) if total > 0 else 0.0
        start_m = w * WINDOW_MINUTES
        end_m = (w + 1) * WINDOW_MINUTES
        results.append(
            {
                "window": w,
                "label": f"{start_m}-{end_m}m",
                "total": total,
                "err5xx": err5xx,
                "rate": rate,
                "passed": rate <= max_rate,
            }
        )
    return results


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print("Uso: window_check.py <resistencia.console.log> [max_error_rate]", file=sys.stderr)
        return 2
    max_rate = float(argv[2]) if len(argv) == 3 else DEFAULT_MAX_RATE
    with open(argv[1], encoding="utf-8", errors="replace") as handle:
        windows = parse_windows(handle)
    if not windows:
        print(f"Ventanas 5m: no hay solicitudes registradas en {argv[1]}")
        return 1
    evaluated = evaluate_windows(windows, max_rate=max_rate)
    failed = 0
    for item in evaluated:
        status = "pasa" if item["passed"] else "falla"
        pct = item["rate"] * 100.0
        limit_pct = max_rate * 100.0
        print(
            f"Ventana [{item['label']}]: {status} — {item['err5xx']}/{item['total']} 5xx "
            f"({pct:.2f} %, límite <= {limit_pct:.2f} %)"
        )
        if not item["passed"]:
            failed += 1
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

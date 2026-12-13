#!/usr/bin/env python3
"""Verifica el orden FIFO de la admisión tras el escenario de apertura (change 14-stress-test-rnf).

Cada usuario virtual de `apertura.js` escribe con `console.log` una línea `FIFO {"i", "joined_ms", "cycle"}` al ser
admitido: `joined_ms` es cuándo entró a la cola y `cycle` el vencimiento de su token, que es igual para todos los
admitidos en el mismo ciclo del admission controller. Quien se admite en un ciclo anterior debe haber entrado antes que
quien se admite en uno posterior (con 0,5 s de tolerancia por la carrera de las entradas simultáneas, igual que
`src/backend/e2e/waiting_room_smoke.py`).

Uso: fifo_check.py <apertura.console.log>      Sale con 0 si no hay inversiones y con 1 si las hay o si no hay datos.
Solo biblioteca estándar.
"""

import json
import re
import sys
from collections.abc import Iterable

TOLERANCE_MS = 500
LINE = re.compile(r'msg="FIFO (.*)"\s*$')


def parse_records(lines: Iterable[str]) -> list[dict]:
    """Registros FIFO de la salida de `k6 --console-output` (mensajes entre comillas, con `\\"` escapadas)."""
    records = []
    for line in lines:
        match = LINE.search(line)
        if not match:
            continue
        try:
            records.append(json.loads(json.loads('"' + match.group(1) + '"')))
        except ValueError:
            continue
    return records


def count_inversions(records: list[dict], tolerance_ms: int = TOLERANCE_MS) -> int:
    """Pares de ciclos (anterior, posterior) donde alguien del anterior entró después que alguien del posterior."""
    by_cycle: dict[str, list[int]] = {}
    for record in records:
        by_cycle.setdefault(record["cycle"], []).append(record["joined_ms"])
    cycles = sorted(by_cycle)
    inversions = 0
    for i, early in enumerate(cycles):
        latest_early = max(by_cycle[early])
        for late in cycles[i + 1 :]:
            if latest_early > min(by_cycle[late]) + tolerance_ms:
                inversions += 1
    return inversions


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Uso: fifo_check.py <apertura.console.log>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8", errors="replace") as handle:
        records = parse_records(handle)
    if not records:
        print(f"FIFO: no hay admisiones registradas en {argv[1]} (¿se admitió a alguien?)")
        return 1
    inversions = count_inversions(records)
    cycles = len({record["cycle"] for record in records})
    print(f"FIFO: {len(records)} admitidos en {cycles} ciclos, {inversions} inversiones")
    return 0 if inversions == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

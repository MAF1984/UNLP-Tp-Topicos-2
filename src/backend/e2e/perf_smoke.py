"""Prueba de humo de rendimiento (tarea 12.4): p95 de POST /holds y POST /orders contra el stack real, por el Gateway.

Cada solicitud usa un cliente distinto, registrado y con login real en Identity (los límites por usuario no
interfieren), y compra 1 entrada de la zona general.
POST /orders incluye la llamada a Payments con el mock en `success` (sin latencia de pasarela real). Metas del ADR 012:
POST /holds p95 < 400 ms y POST /orders p95 < 800 ms. Sale con 1 si alguna no se cumple.
Uso: python perf_smoke.py [solicitudes] [hilos]
"""

import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8000")
EVENT_ID = "11111111-1111-4111-8111-111111111111"
GENERAL_ZONE = "44444444-4444-4444-8444-444444444444"
TARGETS_MS = {"POST /holds": 400, "POST /orders": 800}


def call(method: str, path: str, token: str | None, body: dict) -> tuple[int, dict, float]:
    headers = {"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(GATEWAY + path, method=method, data=json.dumps(body).encode(), headers=headers)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, payload = response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        status, payload = error.code, json.loads(error.read() or b"{}")
    return status, payload, (time.perf_counter() - started) * 1000


def p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=100, method="inclusive")[94]


def sign_up_and_log_in(_: int) -> str:
    """Un cliente real de Identity por solicitud (registro + login por el Gateway); no se mide."""
    email, password = f"perf-{uuid.uuid4().hex}@example.com", "Perf-Password-123!"
    call("POST", "/auth/register", None, {"email": email, "password": password, "role": "client"})
    status, tokens, _ = call("POST", "/auth/login", None, {"email": email, "password": password})
    if status != 200:
        raise SystemExit(f"FALLO: login devolvió {status}: {tokens}")
    return tokens["access_token"]


def hold(token: str):
    return call("POST", "/holds", token, {"event_id": EVENT_ID, "zones": [{"section_id": GENERAL_ZONE, "quantity": 1}]})


def main(requests: int, workers: int) -> int:
    with ThreadPoolExecutor(workers) as pool:
        users = list(pool.map(sign_up_and_log_in, range(requests)))
        holds = list(pool.map(hold, users))
        bad = [r for r in holds if r[0] != 201]
        if bad:
            print(f"FALLO: {len(bad)} holds no dieron 201, p. ej. {bad[0][:2]}")
            return 1
        orders = list(pool.map(lambda pair: call("POST", "/orders", pair[0], {"hold_id": pair[1][1]["hold_id"]}),
                               zip(users, holds, strict=True)))
    bad = [r for r in orders if r[0] != 202]
    if bad:
        print(f"FALLO: {len(bad)} órdenes no dieron 202, p. ej. {bad[0][:2]}")
        return 1
    ok = True
    for name, results in (("POST /holds", holds), ("POST /orders", orders)):
        times = [r[2] for r in results]
        meets = p95(times) < TARGETS_MS[name]
        ok &= meets
        verdict = "CUMPLE" if meets else "NO CUMPLE"
        print(f"{name}: n={len(times)} hilos={workers} mediana={statistics.median(times):.0f} ms "
              f"p95={p95(times):.0f} ms máx={max(times):.0f} ms (meta < {TARGETS_MS[name]} ms) {verdict}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 200, int(sys.argv[2]) if len(sys.argv) > 2 else 10))

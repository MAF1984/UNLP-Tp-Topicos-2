"""Prueba acotada de carga de caché (tarea 7.2): p95 y hit ratio de GET /events/{id} por el Gateway.

Usa solo la biblioteca estándar (`http.client` con keep-alive por hilo). Calienta la caché con una
lectura y luego dispara N solicitudes concurrentes contra el Gateway midiendo la latencia
(p95 < 200 ms) y el hit ratio (>= 90 %) según las métricas Prometheus expuestas por Catalog
(`cache_requests_total`).

Uso: python cache_perf_smoke.py [solicitudes] [hilos] [event_id]
"""

import http.client
import json
import os
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8000")
CATALOG_METRICS = os.getenv("CATALOG_METRICS_URL", "http://catalog:8002/metrics")
TARGET_P95_MS = 200.0
TARGET_HIT_RATIO = 90.0

_METRIC_RE = re.compile(
    r'^cache_requests_total\{[^}]*cache="event_detail"[^}]*outcome="([^"]+)"[^}]*\}\s+([0-9.eE+-]+)$'
)


def _connect(base_url: str) -> http.client.HTTPConnection:
    parsed = urlsplit(base_url)
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    return cls(parsed.hostname or "localhost", parsed.port, timeout=15)


def fetch_once(base_url: str, path: str) -> tuple[int, dict[str, str], bytes, float]:
    conn = _connect(base_url)
    try:
        started = time.perf_counter()
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body, elapsed_ms
    finally:
        conn.close()


def worker_run(base_url: str, path: str, count: int) -> list[tuple[int, str, float]]:
    results: list[tuple[int, str, float]] = []
    conn = _connect(base_url)
    try:
        for _ in range(count):
            started = time.perf_counter()
            conn.request("GET", path)
            resp = conn.getresponse()
            resp.read()
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            results.append((resp.status, resp.getheader("X-Cache", "-"), elapsed_ms))
    finally:
        conn.close()
    return results


def pick_published_event_id() -> str:
    status, _, body, _ = fetch_once(GATEWAY, "/events")
    if status != 200:
        raise SystemExit(f"FALLO: GET /events devolvió {status}")
    items = json.loads(body or b"{}").get("items", [])
    if not items:
        raise SystemExit("FALLO: no hay eventos publicados en /events para probar")
    return str(items[0]["id"])


def read_event_detail_metrics() -> dict[str, float]:
    parsed = urlsplit(CATALOG_METRICS)
    base = f"{parsed.scheme}://{parsed.netloc}"
    status, _, body, _ = fetch_once(base, parsed.path or "/metrics")
    if status != 200:
        raise SystemExit(f"FALLO: GET {CATALOG_METRICS} devolvió {status}")
    counts: dict[str, float] = {}
    for line in body.decode("utf-8", errors="replace").splitlines():
        match = _METRIC_RE.match(line.strip())
        if match:
            counts[match.group(1)] = float(match.group(2))
    return counts


def p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=100, method="inclusive")[94]


def main(requests: int, workers: int, event_id: str | None) -> int:
    target_id = event_id or pick_published_event_id()
    path = f"/events/{target_id}"

    warm_status, warm_headers, _, _ = fetch_once(GATEWAY, path)
    if warm_status != 200:
        print(f"FALLO: calentamiento GET {path} devolvió {warm_status}")
        return 1
    print(f"Calentamiento GET {path}: HTTP {warm_status}, X-Cache={warm_headers.get('x-cache', '-')}")

    per_worker = [requests // workers + (1 if i < requests % workers else 0) for i in range(workers)]
    before = read_event_detail_metrics()
    with ThreadPoolExecutor(workers) as pool:
        batches = list(pool.map(lambda c: worker_run(GATEWAY, path, c), per_worker))
    after = read_event_detail_metrics()

    results = [item for batch in batches for item in batch]
    bad = [r for r in results if r[0] != 200]
    if bad:
        print(f"FALLO: {len(bad)} lecturas no dieron 200 (ej. HTTP {bad[0][0]})")
        return 1

    times = [r[2] for r in results]
    header_hits = sum(1 for r in results if r[1] == "HIT")

    deltas = {k: after.get(k, 0.0) - before.get(k, 0.0) for k in set(before) | set(after)}
    metric_hits = deltas.get("hit", 0.0)
    metric_total = sum(deltas.values())
    hit_ratio = (metric_hits / metric_total * 100.0) if metric_total > 0 else 0.0

    p95_ms = p95(times)
    ok_p95 = p95_ms < TARGET_P95_MS
    ok_ratio = hit_ratio >= TARGET_HIT_RATIO

    print(
        f"GET /events/{{id}}: n={len(times)} hilos={workers} "
        f"mediana={statistics.median(times):.1f} ms p95={p95_ms:.1f} ms máx={max(times):.1f} ms "
        f"(meta < {TARGET_P95_MS:.0f} ms) {'CUMPLE' if ok_p95 else 'NO CUMPLE'}"
    )
    print(
        f"Métricas Catalog (event_detail): hits={int(metric_hits)}/{int(metric_total)} "
        f"hit_ratio={hit_ratio:.1f}% (X-Cache HIT={header_hits}/{len(times)}, meta >= {TARGET_HIT_RATIO:.0f}%) "
        f"{'CUMPLE' if ok_ratio else 'NO CUMPLE'}"
    )
    return 0 if (ok_p95 and ok_ratio) else 1


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    w = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    eid = sys.argv[3] if len(sys.argv) > 3 else None
    sys.exit(main(n, w, eid))

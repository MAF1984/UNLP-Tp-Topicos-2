"""Apertura simulada de un evento con sala de espera, de punta a punta por el Gateway (change 12, tareas 7.1 y 7.2).

Solo biblioteca estándar. Se ejecuta dentro de la red de Compose (lo lanza scripts/e2e_waiting_room.sh).

    python waiting_room_smoke.py setup                 # crea y publica un evento con cola y otro sin; imprime su JSON
    E2E_WR='<json>' python waiting_room_smoke.py storm [usuarios]   # apertura con N usuarios (1.000 por defecto)
    E2E_WR='<json>' python waiting_room_smoke.py prepare            # deja a un usuario admitido y a otro sin entrar
    E2E_WR='<json>' python waiting_room_smoke.py degraded           # con redis-queue detenido
    E2E_WR='<json>' python waiting_room_smoke.py recovered          # con redis-queue de vuelta

`storm` verifica: sin token, 403 ADMISSION_REQUIRED; las admisiones no superan N por segundo ni K activos; el orden de
admisión respeta el de entrada; y otro evento sin cola mantiene su latencia (p95 de POST /holds < 400 ms).
Imprime `OK ...` y sale con 0, o `FALLO ...` y sale con 1.
"""

import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8000")
WR_METRICS = os.getenv("WR_METRICS_URL", "http://waiting-room:8004/metrics")
STATE = json.loads(os.getenv("E2E_WR") or "{}")
PASSWORD = "E2e-Password-123!"
ADMIT_PER_SECOND = int(os.getenv("WR_ADMIT_PER_SECOND", "10"))
MAX_ACTIVE = int(os.getenv("WR_MAX_ACTIVE", "100"))
P95_BUDGET_MS = 400.0


def call(method, path, body=None, token=None, headers=None, timeout=30):
    """(status, cuerpo JSON, cabeceras en minúscula)."""
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(
        GATEWAY + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **auth, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}, {k.lower(): v for k, v in response.headers.items()}
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw else {}, {k.lower(): v for k, v in error.headers.items()}


def fail(reason: str):
    print(f"FALLO waiting-room: {reason}")
    sys.exit(1)


def sign_up(role: str = "client") -> str:
    email = f"wr-{role}-{uuid.uuid4().hex[:10]}@example.com"
    status, body, _ = call("POST", "/auth/register", {"email": email, "password": PASSWORD, "role": role})
    if status != 201:
        fail(f"POST /auth/register devolvió {status}: {body}")
    status, tokens, _ = call("POST", "/auth/login", {"email": email, "password": PASSWORD})
    if status != 200:
        fail(f"POST /auth/login devolvió {status}: {tokens}")
    return tokens["access_token"]


def error_code(body: dict) -> str:
    error = body.get("error", body)
    return error.get("code", "") if isinstance(error, dict) else ""


# --------------------------------------------------------------------------------------------------- preparación
def create_event(owner: str, title: str, requires_queue: bool) -> dict:
    starts = datetime.now(UTC) + timedelta(days=30)
    status, event, _ = call("POST", "/events", {
        "title": f"{title} {uuid.uuid4().hex[:6]}", "description": "Apertura simulada", "category": "MUSIC",
        "starts_at": starts.isoformat(), "ends_at": (starts + timedelta(hours=3)).isoformat(),
        "venue": {"name": "Estadio WR", "address": "Av. 25 y 532", "city": "La Plata"},
        "requires_queue": requires_queue,
    }, token=owner)
    if status != 201:
        fail(f"POST /events devolvió {status}: {event}")
    status, zone, _ = call("POST", f"/events/{event['id']}/sections", {
        "name": "Campo", "section_type": "GENERAL", "price_cents": 80000, "capacity": 5000}, token=owner)
    if status != 201:
        fail(f"POST sección devolvió {status}: {zone}")
    status, published, _ = call("POST", f"/events/{event['id']}/publish", token=owner)
    if status != 200:
        fail(f"POST /publish devolvió {status}: {published}")
    return {"event_id": event["id"], "zone": zone["id"]}


def setup() -> None:
    owner = sign_up("event_owner")
    queued, free = create_event(owner, "WR con cola", True), create_event(owner, "WR sin cola", False)
    probe = sign_up()
    deadline = time.monotonic() + 60
    pending = {queued["event_id"], free["event_id"]}
    while pending and time.monotonic() < deadline:  # Catalog -> RabbitMQ -> Ticketing proyecta el evento
        for event_id in list(pending):
            status, availability, _ = call("GET", f"/events/{event_id}/availability")
            if status == 200 and availability.get("status") == "ON_SALE":
                pending.discard(event_id)
        time.sleep(1)
    if pending:
        fail(f"Ticketing no proyectó los eventos a tiempo: {pending}")
    while time.monotonic() < deadline:  # Catalog -> RabbitMQ -> Waiting Room proyecta requires_queue
        status, body, _ = call("POST", f"/waiting-room/events/{queued['event_id']}/join", token=probe)
        if status == 200:
            call("DELETE", f"/waiting-room/events/{queued['event_id']}/position", token=probe)
            break
        time.sleep(1)
    else:
        fail(f"el Waiting Room no proyectó el evento con cola (último {status}: {body})")
    status, body, _ = call("POST", f"/waiting-room/events/{free['event_id']}/join", token=probe)
    if (status, error_code(body)) != (409, "QUEUE_NOT_REQUIRED"):
        fail(f"el evento sin cola debía responder 409 QUEUE_NOT_REQUIRED, no {status}: {body}")
    print(json.dumps({"queued": queued, "free": free}))


def hold(token: str, event: dict, admission: str | None = None):
    headers = {"Idempotency-Key": str(uuid.uuid4()), **({"X-Admission-Token": admission} if admission else {})}
    body = {"event_id": event["event_id"], "zones": [{"section_id": event["zone"], "quantity": 1}]}
    return call("POST", "/holds", body, token, headers)


# --------------------------------------------------------------------------------------------------- apertura
def read_metrics() -> dict[str, float]:
    request = urllib.request.Request(WR_METRICS)
    with urllib.request.urlopen(request, timeout=5) as response:
        text = response.read().decode()
    event = STATE["queued"]["event_id"]
    values = {}
    for name in ("waiting_room_admitted_total", "waiting_room_active", "waiting_room_queue_length"):
        match = re.search(rf'^{name}\{{event="{event}"\}}\s+([0-9.eE+-]+)$', text, re.MULTILINE)
        values[name] = float(match.group(1)) if match else 0.0
    return values


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)] if ordered else 0.0


def storm(users: int) -> None:
    queued, free = STATE["queued"], STATE["free"]
    print(f"== preparación: {users} usuarios virtuales", flush=True)
    with ThreadPoolExecutor(max_workers=32) as pool:
        tokens = list(pool.map(lambda _: sign_up(), range(users + 20 + 2)))
    controls, probe, crowd = tokens[:20], tokens[20], tokens[22:]

    # 1) sin pasar por la cola, comprar en un evento con cola es 403 ADMISSION_REQUIRED
    denied = [hold(t, queued) for t in controls]
    if any((s, error_code(b)) != (403, "ADMISSION_REQUIRED") for s, b, _ in denied):
        fail(f"sin token debía responder 403 ADMISSION_REQUIRED: {[(s, error_code(b)) for s, b, _ in denied][:3]}")
    print("OK control: 20 compras sin token respondieron 403 ADMISSION_REQUIRED", flush=True)

    # 2) latencia de referencia de un evento sin cola
    baseline = []
    for _ in range(30):
        started = time.perf_counter()
        status, body, _ = hold(probe, free)
        baseline.append((time.perf_counter() - started) * 1000)
        if status != 201:
            fail(f"el evento sin cola debía vender sin token: {status} {body}")
    print(f"OK referencia sin cola: p95 de POST /holds = {p95(baseline):.0f} ms", flush=True)

    samples: list[tuple[float, dict[str, float]]] = []
    stop = threading.Event()
    free_latencies: list[float] = []

    def sampler() -> None:
        while not stop.is_set():
            try:
                samples.append((time.monotonic(), read_metrics()))
            except Exception:  # noqa: BLE001 - una muestra perdida no invalida la prueba
                pass
            time.sleep(0.5)

    def free_probe() -> None:
        while not stop.is_set():
            started = time.perf_counter()
            status, _, _ = hold(probe, free)
            if status == 201:
                free_latencies.append((time.perf_counter() - started) * 1000)
            time.sleep(0.25)

    results: dict[int, dict] = {}
    lock = threading.Lock()
    began = time.monotonic()
    deadline = began + float(os.getenv("STORM_TIMEOUT_S", "300"))

    def user_flow(index: int) -> None:
        token, record = crowd[index], {"joined_at": None, "admitted": None, "hold": None, "order": None}
        status, body, _ = call("POST", f"/waiting-room/events/{queued['event_id']}/join", token=token)
        record["joined_at"], record["join_status"] = time.monotonic(), status
        while status == 200 and time.monotonic() < deadline:
            if body.get("status") == "ADMITTED":
                record["admitted"] = {"token": body["admission_token"], "expires_at": body["expires_at"]}
                break
            time.sleep(max(0.5, body.get("poll_after_ms", 2000) / 1000))
            status, body, headers = call("GET", f"/waiting-room/events/{queued['event_id']}/position", token=token)
            if status == 429:
                time.sleep(float(headers.get("retry-after", "1")))
                status = 200
        if record["admitted"]:
            h_status, hold_body, _ = hold(token, queued, record["admitted"]["token"])
            record["hold"] = h_status
            if h_status == 201:
                o_status, _, _ = call("POST", "/orders", {"hold_id": hold_body["hold_id"]}, token,
                                      {"Idempotency-Key": str(uuid.uuid4())})
                record["order"] = o_status
        with lock:
            results[index] = record

    print("== apertura: todos entran a la vez", flush=True)
    threading.Thread(target=sampler, daemon=True).start()
    threading.Thread(target=free_probe, daemon=True).start()
    with ThreadPoolExecutor(max_workers=users) as pool:
        list(pool.map(user_flow, range(users)))
    finished = time.monotonic()
    stop.set()
    time.sleep(1)

    # --- análisis
    joined = sum(1 for r in results.values() if r["join_status"] == 200)
    admitted = [r for r in results.values() if r["admitted"]]
    held = sum(1 for r in admitted if r["hold"] == 201)
    ordered = sum(1 for r in admitted if r["order"] in (200, 201, 202))
    series = [(t - began, m["waiting_room_admitted_total"], m["waiting_room_active"]) for t, m in samples]
    max_active = max((a for _, _, a in series), default=0)
    max_rate = 0.0
    for i, (t0, a0, _) in enumerate(series):  # mayor tasa en ventanas de 10 s (el borde suma hasta 1 ciclo)
        window = [(t, a) for t, a, _ in series[i:] if t - t0 <= 10]
        if len(window) > 1:
            max_rate = max(max_rate, (window[-1][1] - a0) / max(window[-1][0] - t0, 1e-9))
    steps = [(t, a) for t, a, _ in series if a > 0]
    first_up = next(((t, a) for (t, a), (_, prev) in zip(steps, [(0, 0), *steps], strict=False) if a > prev), None)
    mean_rate = (steps[-1][1] - first_up[1]) / max(steps[-1][0] - first_up[0], 1e-9) if first_up and steps else 0.0
    # FIFO: quien se admite en un ciclo anterior (vencimiento menor) entró antes que quien se admite en uno posterior
    by_cycle: dict[str, list[float]] = {}
    for record in admitted:
        by_cycle.setdefault(record["admitted"]["expires_at"], []).append(record["joined_at"])
    cycles = sorted(by_cycle)
    inversions = sum(
        1
        for i, early in enumerate(cycles)
        for late in cycles[i + 1:]
        if max(by_cycle[early]) > min(by_cycle[late]) + 0.5  # 0,5 s de tolerancia por la carrera de las entradas
    )
    free_p95 = p95(free_latencies)
    duration = finished - began
    summary = {
        "usuarios": users, "entraron": joined, "admitidos": len(admitted), "holds_201": held, "ordenes_2xx": ordered,
        "duracion_s": round(duration, 1), "tasa_admision_media": round(mean_rate, 1),
        "tasa_admision_max_10s": round(max_rate, 1), "activos_max": max_active,
        "ciclos_de_admision": len(cycles), "inversiones_fifo": inversions,
        "evento_sin_cola_p95_ms": round(free_p95), "evento_sin_cola_muestras": len(free_latencies),
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)

    problems = []
    if joined != users:
        problems.append(f"solo {joined}/{users} entraron a la cola")
    if len(admitted) != users or held != users:
        problems.append(f"admitidos {len(admitted)}, holds {held} de {users}")
    if mean_rate > ADMIT_PER_SECOND * 1.05 or max_rate > ADMIT_PER_SECOND * 1.15:
        problems.append(f"tasa media {mean_rate:.1f}/s o máx. {max_rate:.1f}/s superan N={ADMIT_PER_SECOND}")
    if max_active > MAX_ACTIVE:
        problems.append(f"activos {max_active} superan K={MAX_ACTIVE}")
    if inversions:
        problems.append(f"{inversions} inversiones del orden FIFO")
    if free_p95 >= P95_BUDGET_MS or len(free_latencies) < 20:
        problems.append(
            f"evento sin cola: p95 {free_p95:.0f} ms con {len(free_latencies)} muestras (límite {P95_BUDGET_MS:.0f})"
        )
    if problems:
        fail("; ".join(problems))
    print(f"OK apertura: {users} usuarios admitidos en orden a {mean_rate:.1f}/s de media (máx. {max_rate:.1f}/s; "
          f"N={ADMIT_PER_SECOND}) y "
          f"{max_active:.0f} activos (K={MAX_ACTIVE}); evento sin cola p95 {free_p95:.0f} ms < {P95_BUDGET_MS:.0f}")


# --------------------------------------------------------------------------------------------------- degradación
def prepare() -> None:
    queued = STATE["queued"]
    admitted_user, fresh_user = sign_up(), sign_up()
    status, body, _ = call("POST", f"/waiting-room/events/{queued['event_id']}/join", token=admitted_user)
    deadline = time.monotonic() + 60
    while status == 200 and body.get("status") != "ADMITTED" and time.monotonic() < deadline:
        time.sleep(1.2)
        status, body, _ = call("GET", f"/waiting-room/events/{queued['event_id']}/position", token=admitted_user)
    if body.get("status") != "ADMITTED":
        fail(f"el usuario no fue admitido a tiempo ({status}: {body})")
    print(json.dumps({"admitted_user": admitted_user, "admission": body["admission_token"], "fresh_user": fresh_user}))


def degraded() -> None:
    queued, free, who = STATE["queued"], STATE["free"], STATE["prepared"]
    status, body, _ = call("POST", f"/waiting-room/events/{queued['event_id']}/join", token=who["fresh_user"])
    if (status, error_code(body)) != (503, "QUEUE_UNAVAILABLE"):
        fail(f"con redis-queue caído el join debía responder 503 QUEUE_UNAVAILABLE, no {status}: {body}")
    status, body, _ = call("GET", f"/waiting-room/events/{queued['event_id']}/position", token=who["admitted_user"])
    if (status, error_code(body)) != (503, "QUEUE_UNAVAILABLE"):
        fail(f"la posición debía responder 503 QUEUE_UNAVAILABLE, no {status}: {body}")
    status, body, _ = hold(who["admitted_user"], queued, who["admission"])
    if status != 201:
        fail(f"quien ya tenía token debía poder comprar: {status} {body}")
    status, body, _ = hold(who["fresh_user"], free)
    if status != 201:
        fail(f"el evento sin cola debía seguir vendiendo: {status} {body}")
    request = urllib.request.Request(WR_METRICS.replace("/metrics", "/health"))
    with urllib.request.urlopen(request, timeout=5) as response:
        health = json.loads(response.read())
    if health["status"] != "degraded":
        fail(f"/health debía informar degraded: {health}")
    print("OK degradación: join y posición 503 QUEUE_UNAVAILABLE; con token se compra; sin cola se vende; "
          "health degraded")


def recovered() -> None:
    queued, who = STATE["queued"], STATE["prepared"]
    deadline = time.monotonic() + 30
    status, body = 0, {}
    while time.monotonic() < deadline:
        status, body, _ = call("POST", f"/waiting-room/events/{queued['event_id']}/join", token=who["fresh_user"])
        if status == 200:
            break
        time.sleep(1)
    else:
        fail(f"tras volver redis-queue el join debía responder 200, no {status}: {body}")
    status, body, _ = hold(who["admitted_user"], queued, who["admission"])
    if status != 201:
        fail(f"el token de admisión debía seguir valiendo tras la recuperación: {status} {body}")
    print("OK recuperación: el join vuelve a responder 200 y el token anterior sigue siendo válido")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "setup":
        setup()
    elif command == "storm":
        storm(int(sys.argv[2]) if len(sys.argv) > 2 else 1000)
    elif command == "prepare":
        prepare()
    elif command == "degraded":
        degraded()
    elif command == "recovered":
        recovered()
    else:
        sys.exit("uso: waiting_room_smoke.py setup|storm [n]|prepare|degraded|recovered")

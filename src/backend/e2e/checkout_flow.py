"""Recorrido de compra de punta a punta contra el Gateway (tarea 12.1). Solo biblioteca estándar.

Uso (dentro de la red de Compose, lo lanza scripts/e2e_checkout.sh):
    python checkout_flow.py setup                      # crea, dota de secciones y publica un evento por el Gateway,
                                                       # espera a que Ticketing lo proyecte e imprime su JSON
    E2E_EVENT='<json de setup>' python checkout_flow.py <escenario> <n_asiento>
Imprime una línea `OK <escenario> ...` y sale con 0, o `FALLO <escenario>: <motivo>` y sale con 1.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8000")
EVENT = json.loads(os.getenv("E2E_EVENT", "{}"))  # {"event_id", "seats": [...]}: lo arma el comando `setup`
EVENT_ID = EVENT.get("event_id", "")
PASSWORD = "E2e-Password-123!"
# escenario -> (estado final esperado de la orden, hay tickets)
EXPECTED = {"success": ("PAID", True), "reject": ("FAILED", False), "timeout": ("PAID", True),
            "late_confirmation": ("PAID", True), "timeout_failed": ("FAILED", False)}


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None, token: str | None = None):
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(
        GATEWAY + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **auth, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def sign_up_and_log_in(scenario: str) -> str:
    """Registra un cliente nuevo en Identity (por el Gateway) y devuelve su access_token (JWT ES256 real)."""
    email = f"e2e-{scenario}-{uuid.uuid4().hex[:8]}@example.com"
    status, body = call("POST", "/auth/register", {"email": email, "password": PASSWORD, "role": "client"})
    if status != 201:
        fail(scenario, f"POST /auth/register devolvió {status}: {body}")
    status, tokens = call("POST", "/auth/login", {"email": email, "password": PASSWORD})
    if status != 200 or not tokens.get("access_token"):
        fail(scenario, f"POST /auth/login devolvió {status}: {tokens}")
    return tokens["access_token"]


def sign_up_owner_and_log_in() -> str:
    email = f"e2e-owner-{uuid.uuid4().hex[:8]}@example.com"
    status, body = call("POST", "/auth/register", {"email": email, "password": PASSWORD, "role": "event_owner"})
    if status != 201:
        fail("setup", f"POST /auth/register (event_owner) devolvió {status}: {body}")
    status, tokens = call("POST", "/auth/login", {"email": email, "password": PASSWORD})
    if status != 200:
        fail("setup", f"POST /auth/login (event_owner) devolvió {status}: {tokens}")
    return tokens["access_token"]


def setup_event() -> None:
    """Crea un evento, lo dota de una sección numerada (6 asientos) y una general, lo publica por el Gateway y espera a
    que Ticketing lo proyecte (GET /events/{id}/availability). Sin siembra manual: el inventario llega por RabbitMQ."""
    token = sign_up_owner_and_log_in()
    starts = datetime.now(UTC) + timedelta(days=30)
    status, event = call("POST", "/events", {
        "title": f"E2E {uuid.uuid4().hex[:6]}", "description": "Recorrido de punta a punta", "category": "MUSIC",
        "starts_at": starts.isoformat(), "ends_at": (starts + timedelta(hours=3)).isoformat(),
        "venue": {"name": "Estadio E2E", "address": "Av. 25 y 532", "city": "La Plata"},
        "participants": [{"name": "Banda E2E", "role": "ARTIST"}],
    }, token=token)
    if status != 201:
        fail("setup", f"POST /events devolvió {status}: {event}")
    event_id = event["id"]
    status, numbered = call("POST", f"/events/{event_id}/sections", {
        "name": "Platea", "section_type": "NUMBERED", "price_cents": 150000, "rows": [{"row_label": "A", "count": 6}],
    }, token=token)
    if status != 201:
        fail("setup", f"POST sección NUMBERED devolvió {status}: {numbered}")
    status, general = call("POST", f"/events/{event_id}/sections", {
        "name": "Campo", "section_type": "GENERAL", "price_cents": 80000, "capacity": 100,
    }, token=token)
    if status != 201:
        fail("setup", f"POST sección GENERAL devolvió {status}: {general}")
    status, published = call("POST", f"/events/{event_id}/publish", token=token)
    if status != 200:
        fail("setup", f"POST /publish devolvió {status}: {published}")

    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:  # relay de Catalog -> RabbitMQ -> consumidor de Ticketing
        status, availability = call("GET", f"/events/{event_id}/availability")
        if status == 200 and availability.get("status") == "ON_SALE":
            break
        time.sleep(1)
    else:
        fail("setup", f"Ticketing no proyectó el evento a tiempo (último estado {status}: {availability})")
    status, seats = call("GET", f"/events/{event_id}/sections/{numbered['id']}/seats")
    if status != 200:
        fail("setup", f"GET asientos devolvió {status}: {seats}")
    items = seats["items"] if isinstance(seats, dict) else seats
    print(json.dumps({"event_id": event_id, "seats": [seat["id"] for seat in items]}))


def hold_seat(seat: str, token: str):
    body = {"event_id": EVENT_ID, "seat_ids": [seat]}
    return call("POST", "/holds", body, {"Idempotency-Key": str(uuid.uuid4())}, token)


def fail(scenario: str, reason: str):
    print(f"FALLO {scenario}: {reason}")
    sys.exit(1)


def main(scenario: str, seat_number: int) -> None:
    expected_status, expects_tickets = EXPECTED[scenario]
    seat = EVENT["seats"][seat_number]
    token = sign_up_and_log_in(scenario)
    status, me = call("GET", "/auth/me", token=token)
    if status != 200 or me.get("role") != "client":
        fail(scenario, f"GET /auth/me devolvió {status}: {me}")
    status, hold = hold_seat(seat, token)
    if status != 201:
        fail(scenario, f"POST /holds devolvió {status}: {hold}")
    status, order = call("POST", "/orders", {"hold_id": hold["hold_id"]}, {"Idempotency-Key": str(uuid.uuid4())}, token)
    if status != 202 or order.get("status") != "PENDING_PAYMENT":
        fail(scenario, f"POST /orders debía dar 202 PENDING_PAYMENT y dio {status}: {order}")

    deadline, final = time.monotonic() + 45, {}
    while time.monotonic() < deadline:
        _, final = call("GET", f"/orders/{order['order_id']}", token=token)
        if final.get("status") != "PENDING_PAYMENT":
            break
        time.sleep(1)
    if final.get("status") != expected_status:
        fail(scenario, f"la orden terminó {final.get('status')} y se esperaba {expected_status}: {final}")
    tickets = final.get("tickets") or []
    if bool(tickets) != expects_tickets:
        fail(scenario, f"tickets: {len(tickets)} (se esperaba {'al menos uno' if expects_tickets else 'ninguno'})")
    detail = f"tickets={len(tickets)}"
    if expected_status == "FAILED":  # el hold se liberó: el mismo asiento se puede volver a retener
        status, again = hold_seat(seat, token)
        if status != 201:
            fail(scenario, f"el asiento no quedó libre tras el fallo: {status} {again}")
        call("DELETE", f"/holds/{again['hold_id']}", headers={"If-Match": str(again["version"])}, token=token)
        detail += " asiento_liberado=si"
    print(f"OK {scenario}: orden {final['status']} {detail}")


def security_checks() -> None:
    """Con Identity real: sin token 401; un admin no compra (403 del Gateway); un X-User-Id falso se ignora."""
    status, body = call("POST", "/holds", {"event_id": EVENT_ID, "seat_ids": []})
    if status != 401:
        fail("seguridad", f"sin token se esperaba 401 y dio {status}: {body}")
    status, tokens = call("POST", "/auth/login", {
        "email": os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@ticketera.local"),
        "password": os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "AdminSecret123!"),
    })
    if status != 200:
        fail("seguridad", f"el login del admin bootstrap devolvió {status}: {tokens}")
    status, body = call("POST", "/holds", {"event_id": EVENT_ID, "seat_ids": []}, token=tokens["access_token"])
    if status != 403:
        fail("seguridad", f"un admin no compra: se esperaba 403 y dio {status}: {body}")
    token = sign_up_and_log_in("seguridad")
    status, body = call("GET", f"/orders/{uuid.uuid4()}", token=token, headers={"X-User-Id": str(uuid.uuid4())})
    if status != 404:
        fail("seguridad", f"una orden inexistente debía dar 404 y dio {status}: {body}")
    print("OK seguridad: sin token 401, un admin no compra (403) y el X-User-Id del cliente se ignora")


if __name__ == "__main__":
    if sys.argv[1] == "setup":
        setup_event()
    elif sys.argv[1] == "seguridad":
        security_checks()
    else:
        main(sys.argv[1], int(sys.argv[2]))

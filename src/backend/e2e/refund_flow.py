"""Recorrido E2E de devoluciones con aprobación administrativa y Saga (11-refunds-saga, ADR 008 rev. 2).

Solo biblioteca estándar. Lo ejecuta scripts/e2e_refund.sh dentro de la red de Docker Compose:
  1. Event owner publica un evento (Catalog -> RabbitMQ -> Ticketing).
  2. Cliente A compra un asiento y espera orden PAID.
  3. Cliente A solicita devolución (POST /refunds -> 201 REQUESTED).
  4. Admin hace login, lista devoluciones pendientes (GET /refunds?status=REQUESTED)
     y aprueba (POST /refunds/{id}/approve).
  5. Ticketing -> Outbox -> RabbitMQ -> Payments -> RabbitMQ -> Ticketing completa la Saga:
     refund COMPLETED, orden REFUNDED, tickets REFUNDED, asiento liberado.
  6. Cliente B vuelve a retener y comprar exactamente el mismo asiento (confirmando inventario liberado).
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
ADMIN_EMAIL = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@ticketera.local")
ADMIN_PASSWORD = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "AdminSecret123!")
PASSWORD = "E2e-Refund-Password-123!"


def fail(step: str, msg: str) -> None:
    print(f"FALLO {step}: {msg}")
    sys.exit(1)


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None, token: str | None = None):
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(
        GATEWAY + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **auth, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        raw = err.read() or b"{}"
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw.decode("utf-8", errors="replace")}
        return err.code, parsed


def register_and_login(role: str, label: str) -> str:
    email = f"e2e-refund-{label}-{uuid.uuid4().hex[:8]}@example.com"
    status, body = call("POST", "/auth/register", {"email": email, "password": PASSWORD, "role": role})
    if status != 201:
        fail(f"register-{label}", f"{status}: {body}")
    status, tokens = call("POST", "/auth/login", {"email": email, "password": PASSWORD})
    if status != 200 or not tokens.get("access_token"):
        fail(f"login-{label}", f"{status}: {tokens}")
    return tokens["access_token"]


def login_admin() -> str:
    status, tokens = call("POST", "/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    if status != 200 or not tokens.get("access_token"):
        fail("login-admin", f"{status}: {tokens}")
    return tokens["access_token"]


def publish_event() -> tuple[str, str]:
    owner_token = register_and_login("event_owner", "owner")
    starts = datetime.now(UTC) + timedelta(days=30)
    status, ev = call(
        "POST",
        "/events",
        {
            "title": f"E2E Refund {uuid.uuid4().hex[:6]}",
            "description": "Evento para prueba E2E de devoluciones",
            "category": "MUSIC",
            "starts_at": starts.isoformat(),
            "ends_at": (starts + timedelta(hours=3)).isoformat(),
            "venue": {"name": "Estadio Refund", "address": "Calle 1", "city": "La Plata"},
            "participants": [{"name": "Banda Refund", "role": "ARTIST"}],
        },
        token=owner_token,
    )
    if status != 201:
        fail("create-event", f"{status}: {ev}")
    event_id = ev["id"]

    status, sec = call(
        "POST",
        f"/events/{event_id}/sections",
        {"name": "Platea", "section_type": "NUMBERED", "price_cents": 150000, "rows": [{"row_label": "A", "count": 2}]},
        token=owner_token,
    )
    if status != 201:
        fail("create-section", f"{status}: {sec}")

    status, pub = call("POST", f"/events/{event_id}/publish", token=owner_token)
    if status != 200:
        fail("publish-event", f"{status}: {pub}")

    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        st, avail = call("GET", f"/events/{event_id}/availability")
        if st == 200 and avail.get("status") == "ON_SALE":
            break
        time.sleep(1)
    else:
        fail("project-event", f"Ticketing no proyectó el evento: {st} {avail}")

    status, seats = call("GET", f"/events/{event_id}/sections/{sec['id']}/seats")
    if status != 200:
        fail("list-seats", f"{status}: {seats}")
    items = seats["items"] if isinstance(seats, dict) else seats
    return event_id, items[0]["id"]


def buy_seat(event_id: str, seat_id: str, token: str, label: str) -> str:
    st, hold = call(
        "POST",
        "/holds",
        {"event_id": event_id, "seat_ids": [seat_id]},
        {"Idempotency-Key": str(uuid.uuid4())},
        token=token,
    )
    if st != 201:
        fail(f"hold-{label}", f"{st}: {hold}")
    st, order = call(
        "POST",
        "/orders",
        {"hold_id": hold["hold_id"]},
        {"Idempotency-Key": str(uuid.uuid4())},
        token=token,
    )
    if st != 202:
        fail(f"order-{label}", f"{st}: {order}")
    order_id = order["order_id"]

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        st, current = call("GET", f"/orders/{order_id}", token=token)
        if st == 200 and current.get("status") == "PAID":
            return order_id
        time.sleep(1)
    fail(f"wait-paid-{label}", f"Orden {order_id} no llegó a PAID: {current}")
    return order_id


def main() -> None:
    event_id, seat_id = publish_event()
    print(f"OK setup event_id={event_id} seat_id={seat_id}")

    client_a = register_and_login("client", "alice")
    order_a = buy_seat(event_id, seat_id, client_a, "alice")
    print(f"OK compra inicial order_id={order_a} status=PAID")

    st, refund = call(
        "POST",
        "/refunds",
        {"order_id": order_a, "reason": "E2E devolución cliente"},
        {"Idempotency-Key": str(uuid.uuid4())},
        token=client_a,
    )
    if st != 201 or refund.get("status") != "REQUESTED":
        fail("request-refund", f"{st}: {refund}")
    refund_id = refund["refund_id"]
    print(f"OK solicitud refund_id={refund_id} status=REQUESTED")

    admin_token = login_admin()
    st, pending = call("GET", "/refunds?status=REQUESTED&page=1&page_size=20", token=admin_token)
    if st != 200 or not any(i["refund_id"] == refund_id for i in pending.get("items", [])):
        fail("admin-list", f"{st}: {pending}")

    st, approved = call(
        "POST",
        f"/refunds/{refund_id}/approve",
        {"note": "Aprobado en E2E"},
        token=admin_token,
    )
    if st != 200 or approved.get("status") != "REFUND_IN_PROGRESS":
        fail("admin-approve", f"{st}: {approved}")
    print(f"OK aprobación refund_id={refund_id} status=REFUND_IN_PROGRESS")

    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        st, ref_now = call("GET", f"/refunds/{refund_id}", token=client_a)
        if st == 200 and ref_now.get("status") == "COMPLETED":
            break
        time.sleep(1)
    else:
        fail("saga-complete", f"Refund no llegó a COMPLETED: {st} {ref_now}")

    st, ord_now = call("GET", f"/orders/{order_a}", token=client_a)
    if st != 200 or ord_now.get("status") != "REFUNDED":
        fail("order-refunded", f"{st}: {ord_now}")
    print(f"OK Saga completa refund_id={refund_id} status=COMPLETED order_status=REFUNDED")

    # Cliente B puede volver a comprar el mismo asiento liberado
    client_b = register_and_login("client", "bob")
    order_b = buy_seat(event_id, seat_id, client_b, "bob")
    print(f"OK recompra asiento liberado seat_id={seat_id} order_id={order_b} status=PAID")


if __name__ == "__main__":
    main()

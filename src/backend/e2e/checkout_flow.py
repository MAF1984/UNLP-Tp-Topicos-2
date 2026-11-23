"""Recorrido de compra de punta a punta contra el Gateway (tarea 12.1). Solo biblioteca estándar.

Uso (dentro de la red de Compose, lo lanza scripts/e2e_checkout.sh):
    python checkout_flow.py <escenario> <n_asiento>
Imprime una línea `OK <escenario> ...` y sale con 0, o `FALLO <escenario>: <motivo>` y sale con 1.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8000")
EVENT_ID = "11111111-1111-4111-8111-111111111111"
USER = "22222222-2222-2222-2222-222222222222"
AUTH = {"Authorization": f"Bearer dev:{USER}:CUSTOMER"}
# escenario -> (estado final esperado de la orden, hay tickets)
EXPECTED = {"success": ("PAID", True), "reject": ("FAILED", False), "timeout": ("PAID", True),
            "late_confirmation": ("PAID", True), "timeout_failed": ("FAILED", False)}


def call(method: str, path: str, body: dict | None = None, headers: dict | None = None):
    request = urllib.request.Request(
        GATEWAY + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **AUTH, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def hold_seat(seat: str):
    body = {"event_id": EVENT_ID, "seat_ids": [seat]}
    return call("POST", "/holds", body, {"Idempotency-Key": str(uuid.uuid4())})


def fail(scenario: str, reason: str):
    print(f"FALLO {scenario}: {reason}")
    sys.exit(1)


def main(scenario: str, seat_number: int) -> None:
    expected_status, expects_tickets = EXPECTED[scenario]
    seat = f"a0000000-0000-4000-8000-{seat_number:012d}"
    status, hold = hold_seat(seat)
    if status != 201:
        fail(scenario, f"POST /holds devolvió {status}: {hold}")
    status, order = call("POST", "/orders", {"hold_id": hold["hold_id"]}, {"Idempotency-Key": str(uuid.uuid4())})
    if status != 202 or order.get("status") != "PENDING_PAYMENT":
        fail(scenario, f"POST /orders debía dar 202 PENDING_PAYMENT y dio {status}: {order}")

    deadline, final = time.monotonic() + 45, {}
    while time.monotonic() < deadline:
        _, final = call("GET", f"/orders/{order['order_id']}")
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
        status, again = hold_seat(seat)
        if status != 201:
            fail(scenario, f"el asiento no quedó libre tras el fallo: {status} {again}")
        call("DELETE", f"/holds/{again['hold_id']}", headers={"If-Match": str(again["version"])})
        detail += " asiento_liberado=si"
    print(f"OK {scenario}: orden {final['status']} {detail}")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))

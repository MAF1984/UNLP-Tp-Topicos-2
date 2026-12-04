"""Estado de la compra en la sesión: el hold activo y las órdenes del usuario (huecos 2 y 3 del backend, design 8)."""

import uuid
from typing import Any

from flask import current_app, session

from web_app.formatting import parse_instant

HOLD_KEY = "active_hold"
ORDERS_KEY = "orders"
MAX_ORDERS = 20
ORDER_POLL_WINDOW_S = 60


def now() -> float:
    return current_app.extensions["clock"]()


def new_idempotency_key() -> str:
    return str(uuid.uuid4())


def valid_idempotency_key(value: str | None) -> str:
    """Devuelve la clave si es un UUID v4; si falta o es inválida, genera una nueva (nunca se envía una ausente)."""
    try:
        parsed = uuid.UUID(value or "")
    except ValueError:
        return new_idempotency_key()
    return str(parsed) if parsed.version == 4 and str(parsed) == (value or "").lower() else new_idempotency_key()


# --- Hold activo ---


def get_hold() -> dict[str, Any] | None:
    return session.get(HOLD_KEY)


def store_hold(hold: dict[str, Any]) -> None:
    session[HOLD_KEY] = hold


def clear_hold() -> None:
    session.pop(HOLD_KEY, None)


def seconds_left(hold: dict[str, Any]) -> int:
    until = parse_instant(hold.get("held_until"))
    return 0 if until is None else max(0, int(until - now()))


def blocking_hold() -> dict[str, Any] | None:
    """El hold que impide crear otro: vigente y todavía sin orden."""
    hold = get_hold()
    return hold if hold and not hold.get("order_id") and seconds_left(hold) > 0 else None


# --- Órdenes de la sesión ---


def orders() -> list[dict[str, Any]]:
    """Órdenes registradas, de la más reciente a la más antigua."""
    return sorted(session.get(ORDERS_KEY, []), key=lambda o: o.get("created_at", 0), reverse=True)


def order_record(order_id: str) -> dict[str, Any] | None:
    return next((o for o in session.get(ORDERS_KEY, []) if o.get("order_id") == order_id), None)


def remember_order(hold: dict[str, Any], order_id: str) -> None:
    """Registra la orden creada (una sola vez por id) y conserva solo las más recientes."""
    current = list(session.get(ORDERS_KEY, []))
    if not any(o.get("order_id") == order_id for o in current):
        current.append(
            {
                "order_id": order_id,
                "event_id": hold["event_id"],
                "event_title": hold.get("event_title", ""),
                "created_at": now(),
                "labels": hold.get("labels", {"seat": {}, "zone": {}}),
            }
        )
    session[ORDERS_KEY] = sorted(current, key=lambda o: o.get("created_at", 0), reverse=True)[:MAX_ORDERS]


def polling_allowed(order_id: str) -> bool:
    """Se consulta automáticamente solo durante los primeros 60 s de una orden creada en esta sesión."""
    record = order_record(order_id)
    return record is not None and now() - record.get("created_at", 0) < ORDER_POLL_WINDOW_S

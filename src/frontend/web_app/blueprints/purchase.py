"""Compra del cliente: hold con cuenta regresiva, orden con seguimiento del pago y 'Mis tickets'.

Se apoya en lo que expone el Gateway hoy: el hold activo y las órdenes viven en la sesión (design, decisiones 7 y 8).
"""

import contextlib
import uuid
from typing import Any

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from web_app import purchase_state as state
from web_app.access import role_required
from web_app.blueprints.events import EventLayout, event_not_found, load_layout, render_event_page
from web_app.deps import get_gateway
from web_app.errors import ApiError, friendly_message

bp = Blueprint("purchase", __name__)
_NO_ACTIVE_HOLD_MSG = "No tenés una reserva activa."
_EVENTS_LIST_ENDPOINT = "events.list_events"
_ADMISSION_TOKENS_KEY = "admission_tokens"

MAX_ZONE_QUANTITY = 100
TRANSPORT_CODES = frozenset({"UPSTREAM_UNAVAILABLE", "UPSTREAM_TIMEOUT"})
FINAL_STATUSES = frozenset({"PAID", "FAILED", "EXPIRED", "FAILED_LATE_PAYMENT", "REFUNDED"})
REFUND_STATUS_LABELS: dict[str, str] = {
    "REQUESTED": "Devolución pendiente de aprobación",
    "REFUND_IN_PROGRESS": "Devolución en curso",
    "COMPLETED": "Devolución completada",
    "REJECTED": "Devolución rechazada",
    "FAILED": "Devolución fallida",
}
RE_REQUESTABLE_REFUND_STATUSES = frozenset({"REJECTED", "FAILED"})
FAILURE_MESSAGES = {
    "PAYMENT_FAILED": "El pago fue rechazado. Los lugares fueron liberados.",
    "PAYMENTS_REJECTED": "El servicio de pagos rechazó la solicitud. Los lugares fueron liberados.",
}
GENERIC_FAILURE = "La compra no se pudo completar. Los lugares fueron liberados."


def _event_url(event_id: str) -> str:
    return url_for("events.detail", event_id=event_id)


client_only = role_required("client")


def _client_only_with_event(view):
    """Cliente con sesión; un visitante vuelve al detalle del evento después de iniciar sesión."""
    return role_required("client", next_from=lambda event_id: _event_url(event_id))(view)


def _as_uuid(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


# --- Selección y creación del hold ---


def _parse_selection(form) -> tuple[list[str], dict[str, int]] | str:
    """Asientos y cantidades por zona del formulario; devuelve un mensaje si algo es inválido."""
    seat_ids: list[str] = []
    for raw in form.getlist("seat"):
        seat_id = _as_uuid(raw)
        if seat_id is None:
            return "La selección no es válida. Volvé a elegir tus entradas."
        if seat_id not in seat_ids:
            seat_ids.append(seat_id)
    zones: dict[str, int] = {}
    for name, raw in form.items():
        if not name.startswith("zone_"):
            continue
        section_id, text = _as_uuid(name[len("zone_"):]), raw.strip()
        if section_id is None:
            return "La selección no es válida. Volvé a elegir tus entradas."
        if text in ("", "0"):
            continue
        if not text.isdigit() or int(text) > MAX_ZONE_QUANTITY:
            return "La cantidad elegida no es válida."
        zones[section_id] = int(text)
    return seat_ids, zones


def _labels_and_lines(layout: EventLayout, seat_ids: list[str], zones: dict[str, int]):
    sections = {s["id"]: s for s in layout.sections}
    seat_index = {
        seat["id"]: (section, row["label"], seat)
        for section in layout.sections
        for row in section["rows"]
        for seat in row["seats"]
    }
    labels: dict[str, dict[str, str]] = {"seat": {}, "zone": {}}
    lines: list[dict[str, Any]] = []
    for seat_id in seat_ids:
        found = seat_index.get(seat_id)
        if found is None:
            label, price = f"Asiento {seat_id[:8]}", 0
        else:
            section, row, seat = found
            label, price = f"{section['name']}, fila {row}, asiento {seat['number']}", section.get("price_cents", 0)
        labels["seat"][seat_id] = label
        lines.append({"label": label, "quantity": 1, "unit_price_cents": price})
    for section_id, quantity in zones.items():
        section = sections.get(section_id)
        label, price = (section["name"], section.get("price_cents", 0)) if section else (f"Zona {section_id[:8]}", 0)
        labels["zone"][section_id] = label
        lines.append({"label": label, "quantity": quantity, "unit_price_cents": price})
    currency = next((s.get("currency") for s in layout.sections if s.get("currency")), "ARS")
    return labels, lines, currency


def _wait_text(exc: ApiError, base: str) -> str:
    return f"{base} Esperá {exc.retry_after} segundos y volvé a intentar." if exc.retry_after else base


def _limits_text(layout: EventLayout) -> str:
    limits = ", ".join(f"{s['name']}: {s['max_per_order']}" for s in layout.sections if s.get("max_per_order"))
    base = friendly_message(ApiError(422, "LIMIT_EXCEEDED", "", ""))
    return f"{base} Máximos por sección: {limits}." if limits else base


def _build_hold_payload(event_id: str, seat_ids: list[str], zones: dict[str, int]) -> dict[str, Any]:
    payload: dict[str, Any] = {"event_id": event_id}
    if seat_ids:
        payload["seat_ids"] = seat_ids
    if zones:
        payload["zones"] = [{"section_id": section_id, "quantity": quantity} for section_id, quantity in zones.items()]
    return payload


def _get_admission_token(event_id: str) -> str | None:
    tokens = session.get(_ADMISSION_TOKENS_KEY)
    if not isinstance(tokens, dict):
        return None
    entry = tokens.get(event_id)
    return str(entry["token"]) if isinstance(entry, dict) and entry.get("token") else None


def _clear_admission_token(event_id: str) -> None:
    tokens = dict(session.get(_ADMISSION_TOKENS_KEY) or {})
    if event_id in tokens:
        tokens.pop(event_id, None)
        session[_ADMISSION_TOKENS_KEY] = tokens


def _handle_create_hold_error(exc: ApiError, event_id: str, layout: EventLayout, selection_page):
    if exc.code == "ADMISSION_REQUIRED":
        _clear_admission_token(layout.event.get("id", event_id))
        _clear_admission_token(event_id)
        flash(friendly_message(exc), "warning")
        return redirect(url_for("waiting_room.enter", event_id=layout.event.get("id", event_id)))
    if exc.code in ("SEAT_NOT_FOUND", "ZONE_NOT_FOUND"):
        flash(friendly_message(exc), "warning")  # evento todavía no proyectado en Ticketing
        return redirect(_event_url(event_id))
    if exc.code == "IDEMPOTENCY_IN_PROGRESS":
        return selection_page(_wait_text(exc, "La operación sigue en proceso."), 409, new_key=False)
    if exc.code in TRANSPORT_CODES:  # resultado incierto: se conserva la clave para reintentar sin duplicar
        return selection_page(f"{friendly_message(exc)} Podés reintentar con seguridad.", 503, new_key=False)
    if exc.code == "LIMIT_EXCEEDED":
        return selection_page(_limits_text(layout), 422, new_key=True)
    if exc.status in (409, 422):
        return selection_page(friendly_message(exc), exc.status, new_key=True)
    raise exc


@bp.post("/events/<event_id>/hold")
@_client_only_with_event
def create_hold(event_id: str):
    parsed = _parse_selection(request.form)
    if isinstance(parsed, str):
        flash(parsed, "error")
        return redirect(_event_url(event_id))
    seat_ids, zones = parsed
    if not seat_ids and not zones:
        flash("Elegí al menos una entrada para continuar.", "error")
        return redirect(_event_url(event_id))
    if state.blocking_hold() is not None:
        flash("Ya tenés una reserva activa. Confirmala o liberala antes de elegir otras entradas.", "warning")
        return redirect(url_for("purchase.hold_page"))

    key = state.valid_idempotency_key(request.form.get("idempotency_key"))
    try:
        layout = load_layout(event_id)
    except ApiError as exc:
        if exc.status in (404, 422):
            return event_not_found()
        raise
    payload = _build_hold_payload(layout.event.get("id", event_id), seat_ids, zones)

    def selection_page(message: str, status: int, new_key: bool):
        return render_event_page(
            layout,
            status=status,
            error=message,
            selected_seats=frozenset(seat_ids),
            quantities=zones,
            idempotency_key=state.new_idempotency_key() if new_key else key,
        )

    canonical_event_id = layout.event.get("id", event_id)
    admission_token = _get_admission_token(canonical_event_id) or _get_admission_token(event_id)
    try:
        hold = get_gateway().create_hold(payload, key, admission_token=admission_token)
    except ApiError as exc:
        return _handle_create_hold_error(exc, event_id, layout, selection_page)

    labels, lines, currency = _labels_and_lines(layout, seat_ids, zones)
    state.store_hold(
        {
            "hold_id": hold["hold_id"],
            "version": hold["version"],
            "held_until": hold["held_until"],
            "event_id": payload["event_id"],
            "event_title": layout.event.get("title", ""),
            "currency": currency,
            "total_cents": sum(line["unit_price_cents"] * line["quantity"] for line in lines),
            "lines": lines,
            "labels": labels,
            "order_id": None,
        }
    )
    return redirect(url_for("purchase.hold_page"))


# --- Página del hold, confirmación y liberación ---


def _hold_page(hold: dict, *, status: int = 200, error: str | None = None, key: str | None = None):
    html = render_template(
        "hold.html",
        hold=hold,
        remaining=state.seconds_left(hold),
        error=error,
        idempotency_key=key or state.new_idempotency_key(),
        event_url=_event_url(hold["event_id"]),
    )
    return html, status


@bp.get("/hold")
@client_only
def hold_page():
    hold = state.get_hold()
    if hold is None:
        flash(_NO_ACTIVE_HOLD_MSG, "warning")
        return redirect(url_for(_EVENTS_LIST_ENDPOINT))
    if hold.get("order_id"):
        return redirect(url_for("purchase.order_page", order_id=hold["order_id"]))
    if state.seconds_left(hold) <= 0:
        state.clear_hold()
        flash("Tu reserva venció. Volvé al evento para elegir de nuevo.", "warning")
        return redirect(_event_url(hold["event_id"]))
    return _hold_page(hold)


@bp.post("/hold/confirm")
@client_only
def confirm_hold():
    hold = state.get_hold()
    if hold is None:
        flash(_NO_ACTIVE_HOLD_MSG, "warning")
        return redirect(url_for(_EVENTS_LIST_ENDPOINT))
    key = state.valid_idempotency_key(request.form.get("idempotency_key"))
    try:
        order = get_gateway().create_order(hold["hold_id"], key)
    except ApiError as exc:
        if exc.code in ("HOLD_EXPIRED", "HOLD_NOT_FOUND"):
            state.clear_hold()
            flash("Tu reserva venció. Volvé al evento para elegir de nuevo.", "warning")
            return redirect(_event_url(hold["event_id"]))
        if exc.code == "PAYMENTS_UNAVAILABLE":
            text = friendly_message(exc)
            if exc.retry_after:
                text = f"No podemos aceptar compras en este momento. Volvé a intentar en {exc.retry_after} segundos."
            return _hold_page(hold, status=503, error=text, key=key)
        if exc.code == "IDEMPOTENCY_IN_PROGRESS":
            return _hold_page(hold, status=409, error=_wait_text(exc, "La operación sigue en proceso."), key=key)
        if exc.code in TRANSPORT_CODES:  # resultado incierto: misma clave para poder reintentar sin duplicar la orden
            text = f"{friendly_message(exc)} Si ya confirmaste, reintentar es seguro: no se duplica la compra."
            return _hold_page(hold, status=503, error=text, key=key)
        if exc.status in (409, 422):
            return _hold_page(hold, status=exc.status, error=friendly_message(exc), key=state.new_idempotency_key())
        raise
    order_id = order["order_id"]
    state.remember_order(hold, order_id)
    state.store_hold({**hold, "order_id": order_id})  # el hold queda asociado a su orden (un reenvío es idempotente)
    return redirect(url_for("purchase.order_page", order_id=order_id))


@bp.post("/hold/release")
@client_only
def release_hold():
    hold = state.get_hold()
    if hold is None:
        flash(_NO_ACTIVE_HOLD_MSG, "warning")
        return redirect(url_for(_EVENTS_LIST_ENDPOINT))
    event_url = _event_url(hold["event_id"])
    try:
        get_gateway().release_hold(hold["hold_id"], hold["version"])
    except ApiError as exc:
        messages = {
            "STALE_VERSION": "La reserva cambió mientras la mirabas. Volvé a elegir tus entradas.",
            "HOLD_HAS_ORDER": "Esa reserva ya tiene una orden en curso y no se puede liberar.",
            "HOLD_NOT_FOUND": "La reserva venció o ya no existe.",
        }
        if exc.code not in messages:
            raise
        state.clear_hold()
        flash(messages[exc.code], "warning")
        return redirect(event_url)
    state.clear_hold()
    flash("Reserva liberada.", "success")
    return redirect(event_url)


# --- Orden y seguimiento del pago ---


def _order_context(order_id: str) -> dict[str, Any]:
    """Estado de la orden para el fragmento; un error transitorio se muestra ahí y no como página de error."""
    record = state.order_record(order_id)
    labels = (record or {}).get("labels", {"seat": {}, "zone": {}})
    context: dict[str, Any] = {
        "order_id": order_id,
        "status_url": url_for("purchase.order_status", order_id=order_id),
        "event_url": _event_url(record["event_id"]) if record else None,
        "order": None,
        "error": None,
        "poll": False,
        "tickets": [],
    }
    try:
        order = get_gateway().get_order(order_id)
    except ApiError as exc:
        if exc.status == 401:
            raise
        context["error"] = "No pudimos consultar el estado de la compra en este momento."
        return context
    context["order"] = order
    status = order.get("status")
    context["poll"] = status == "PENDING_PAYMENT" and state.polling_allowed(order_id)
    context["message"] = {
        "EXPIRED": "El tiempo de la reserva venció antes de confirmarse el pago. Los lugares fueron liberados.",
        "FAILED_LATE_PAYMENT": "El pago llegó cuando el lugar ya no estaba disponible. Se solicitó el reembolso.",
        "FAILED": FAILURE_MESSAGES.get(order.get("failure_reason"), GENERIC_FAILURE),
        "REFUNDED": "Esta compra fue reembolsada.",
    }.get(status)
    context["tickets"] = [_ticket_label(t, labels) for t in order.get("tickets", [])]
    context["final"] = status in FINAL_STATUSES
    return context


def _ticket_label(ticket: dict, labels: dict) -> str:
    if ticket.get("seat_id"):
        return labels.get("seat", {}).get(ticket["seat_id"], f"Asiento {ticket['seat_id'][:8]}")
    zone = labels.get("zone", {}).get(ticket.get("zone_id"), "Zona")
    return f"{zone} (sin asiento fijo)"


def _valid_order_id(order_id: str) -> str:
    parsed = _as_uuid(order_id)
    if parsed is None:
        abort(404)
    return parsed


@bp.get("/orders/<order_id>")
@client_only
def order_page(order_id: str):
    order_id = _valid_order_id(order_id)
    return render_template("order.html", **_order_context(order_id))


@bp.get("/orders/<order_id>/status")
@client_only
def order_status(order_id: str):
    order_id = _valid_order_id(order_id)
    return render_template("_order_status.html", **_order_context(order_id))


# --- Mis tickets ---


def _load_refunds_by_order() -> dict[str, dict[str, Any]]:
    """Mapa order_id -> devolución más reciente del usuario; se degrada en silencio ante error transitorio."""
    try:
        payload = get_gateway().list_refunds(page=1, page_size=50)
    except ApiError as exc:
        if exc.status == 401:
            raise
        return {}
    by_order: dict[str, dict[str, Any]] = {}
    for item in (payload or {}).get("items", []):
        order_id = item.get("order_id")
        if order_id and order_id not in by_order:
            by_order[order_id] = item
    return by_order


def _resolve_ticket_event_titles(records: list[dict[str, Any]]) -> dict[str, str]:
    titles: dict[str, str] = {}
    missing = {str(rec["event_id"]) for rec in records if rec.get("event_id") and not rec.get("event_title")}
    for event_id in missing:
        with contextlib.suppress(ApiError):
            ev = get_gateway().get_event(event_id)
            if isinstance(ev, dict) and ev.get("title"):
                titles[event_id] = str(ev["title"])
    return titles


def _merge_remote_order_records(
    items: list[dict[str, Any]],
    local_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in items:
        oid = item.get("order_id")
        if not oid:
            continue
        local = local_by_id.get(oid) or {}
        records.append(
            {
                "order_id": oid,
                "event_id": local.get("event_id") or item.get("event_id", ""),
                "event_title": local.get("event_title", ""),
                "labels": local.get("labels", {"seat": {}, "zone": {}}),
            }
        )
    return records


def _load_order_records() -> list[dict[str, Any]]:
    """Consulta `GET /orders` (persistente) y enriquece con etiquetas locales de la sesión si existen."""
    local_orders = state.orders()[: state.MAX_ORDERS]
    local_by_id = {rec["order_id"]: rec for rec in local_orders}
    try:
        remote_page = get_gateway().list_orders(page=1, page_size=state.MAX_ORDERS)
    except ApiError as exc:
        if exc.status == 401:
            raise
        return local_orders
    if not isinstance(remote_page, dict) or "items" not in remote_page:
        return local_orders

    records = _merge_remote_order_records(remote_page.get("items") or [], local_by_id)
    titles = _resolve_ticket_event_titles(records)
    for rec in records:
        if not rec["event_title"]:
            rec["event_title"] = titles.get(rec["event_id"], f"Evento #{str(rec['event_id'])[:8]}")
    return records


def _build_ticket_entry(record: dict[str, Any], order: dict[str, Any], refunds_by_order: dict[str, dict[str, Any]]):
    order_status = order.get("status")
    if order_status not in ("PAID", "REFUNDED"):
        return None
    tickets = [_ticket_label(t, record["labels"]) for t in order.get("tickets", [])]
    refund = refunds_by_order.get(order.get("order_id", record["order_id"]))
    refund_status = refund.get("status") if refund else None
    can_request = order_status == "PAID" and (
        refund_status is None or refund_status in RE_REQUESTABLE_REFUND_STATUSES
    )
    return {
        "record": record,
        "error": False,
        "order": order,
        "tickets": tickets,
        "refund": refund,
        "refund_label": REFUND_STATUS_LABELS.get(refund_status, refund_status) if refund_status else None,
        "can_request_refund": can_request,
        "refund_idempotency_key": state.new_idempotency_key() if can_request else None,
    }


@bp.get("/tickets")
@client_only
def my_tickets():
    refunds_by_order = _load_refunds_by_order()
    records = _load_order_records()
    entries = []
    for record in records:
        try:
            order = get_gateway().get_order(record["order_id"])
        except ApiError as exc:
            if exc.status == 401:
                raise
            entries.append({"record": record, "error": True, "tickets": []})
            continue
        entry = _build_ticket_entry(record, order, refunds_by_order)
        if entry is not None:
            entries.append(entry)
    return render_template("tickets.html", entries=entries, has_orders=bool(records))


@bp.post("/orders/<order_id>/refund")
@client_only
def request_refund(order_id: str):
    order_id = _valid_order_id(order_id)
    reason = (request.form.get("reason") or "").strip()[:500]
    key = state.valid_idempotency_key(request.form.get("idempotency_key"))
    try:
        get_gateway().create_refund(order_id, reason, key)
    except ApiError as exc:
        if exc.status == 401:
            raise
        flash(friendly_message(exc), "error")
        return redirect(url_for("purchase.my_tickets"))
    flash("Solicitud de devolución enviada. Queda pendiente de aprobación administrativa.", "success")
    return redirect(url_for("purchase.my_tickets"))

"""Sala de espera virtual FIFO en ByteTicket Web (spec web-waiting-room, ADR 003 rev. 3)."""

import contextlib
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, session, url_for

from web_app.access import role_required
from web_app.deps import get_gateway
from web_app.errors import ApiError, friendly_message

bp = Blueprint("waiting_room", __name__)

_ADMISSION_TOKENS_KEY = "admission_tokens"
_EVENT_DETAIL_ENDPOINT = "events.detail"
_DEFAULT_POLL_MS = 3000


def _valid_event_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        abort(404)


def _save_admission_token(event_id: str, token: str, expires_at: str | None) -> None:
    tokens = dict(session.get(_ADMISSION_TOKENS_KEY) or {})
    tokens[event_id] = {"token": token, "expires_at": expires_at}
    session[_ADMISSION_TOKENS_KEY] = tokens


def _clear_admission_token(event_id: str) -> None:
    tokens = dict(session.get(_ADMISSION_TOKENS_KEY) or {})
    if event_id in tokens:
        tokens.pop(event_id, None)
        session[_ADMISSION_TOKENS_KEY] = tokens


def _load_event_title(event_id: str) -> str:
    with contextlib.suppress(ApiError):
        event = get_gateway().get_event(event_id)
        if isinstance(event, dict) and event.get("title"):
            return str(event["title"])
    return "Evento"


def _status_context(event_id: str, data: dict) -> dict:
    status = str(data.get("status") or "WAITING")
    if status == "ADMITTED" and data.get("admission_token"):
        _save_admission_token(event_id, str(data["admission_token"]), data.get("expires_at"))
    poll_ms = max(1000, int(data.get("poll_after_ms") or _DEFAULT_POLL_MS))
    return {
        "event_id": event_id,
        "status": status,
        "position": data.get("position"),
        "ahead": data.get("ahead"),
        "poll_after_ms": poll_ms,
        "expires_at": data.get("expires_at"),
        "status_url": url_for("waiting_room.status", event_id=event_id),
        "event_url": url_for(_EVENT_DETAIL_ENDPOINT, event_id=event_id),
        "error": None,
    }


@bp.get("/events/<event_id>/waiting-room")
@role_required("client")
def enter(event_id: str):
    valid_id = _valid_event_id(event_id)
    try:
        data = get_gateway().join_waiting_room(valid_id)
    except ApiError as exc:
        if exc.code == "QUEUE_NOT_REQUIRED":
            flash(friendly_message(exc), "info")
            return redirect(url_for(_EVENT_DETAIL_ENDPOINT, event_id=valid_id))
        raise
    context = _status_context(valid_id, data)
    context["event_title"] = _load_event_title(valid_id)
    return render_template("waiting_room.html", **context)


@bp.get("/events/<event_id>/waiting-room/status")
@role_required("client")
def status(event_id: str):
    valid_id = _valid_event_id(event_id)
    gateway = get_gateway()
    try:
        data = gateway.get_waiting_room_position(valid_id)
    except ApiError as exc:
        if exc.status == 401:
            raise
        if exc.code == "NOT_IN_QUEUE":
            try:
                data = gateway.join_waiting_room(valid_id)
            except ApiError as join_exc:
                return render_template(
                    "_waiting_room_status.html",
                    event_id=valid_id,
                    status="ERROR",
                    error=friendly_message(join_exc),
                    status_url=url_for("waiting_room.status", event_id=valid_id),
                    event_url=url_for(_EVENT_DETAIL_ENDPOINT, event_id=valid_id),
                )
        else:
            return render_template(
                "_waiting_room_status.html",
                event_id=valid_id,
                status="ERROR",
                error=friendly_message(exc),
                status_url=url_for("waiting_room.status", event_id=valid_id),
                event_url=url_for(_EVENT_DETAIL_ENDPOINT, event_id=valid_id),
            )
    return render_template("_waiting_room_status.html", **_status_context(valid_id, data))


@bp.post("/events/<event_id>/waiting-room/leave")
@role_required("client")
def leave(event_id: str):
    valid_id = _valid_event_id(event_id)
    with contextlib.suppress(ApiError):
        get_gateway().leave_waiting_room(valid_id)
    _clear_admission_token(valid_id)
    flash("Saliste de la sala de espera.", "info")
    return redirect(url_for(_EVENT_DETAIL_ENDPOINT, event_id=valid_id))

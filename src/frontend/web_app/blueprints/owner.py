"""Panel básico del event_owner: eventos propios, creación, secciones y publicación (spec web-owner-events).

Solo cubre Catalog: al publicar, Catalog envía el evento a Ticketing y la venta se habilita sola (relay de Catalog).
"""

import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for

from web_app.access import role_required
from web_app.deps import get_gateway
from web_app.error_pages import render_error_page
from web_app.errors import ApiError, friendly_message
from web_app.owner_forms import (
    OwnerFormError,
    parse_capacity,
    parse_participants,
    parse_price_cents,
    parse_rows,
    parse_utc_datetime,
)

bp = Blueprint("owner", __name__, url_prefix="/owner")
_OWNER_EVENT_ENDPOINT = "owner.event_page"
owner_only = role_required("event_owner")

PAGE_SIZE = 20
MAX_PAGE = 10_000
STATUSES = ("DRAFT", "PUBLISHED", "CANCELLED")
STATUS_LABELS = {"DRAFT": "Borrador", "PUBLISHED": "Publicado", "CANCELLED": "Cancelado"}
SECTION_TYPES = {"NUMBERED": "Numerada", "GENERAL": "General"}
MAX_NAME = 120


def _event_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _validation_message(exc: ApiError) -> str:
    """Los rechazos de validación del Catalog traen el detalle del campo: se muestra junto al mensaje general."""
    base = friendly_message(exc)
    return f"{base} {exc.message}" if exc.code == "VALIDATION_ERROR" and exc.message else base


def _event_not_found():
    return render_error_page(404, "Evento no encontrado", "El evento que buscás no existe o no está disponible.")


def _int_arg(name: str) -> int:
    try:
        value = int(request.args.get(name, "1"))
    except ValueError:
        return 1
    return value if 1 <= value <= MAX_PAGE else 1


# --- Listado ---


@bp.get("/events")
@owner_only
def list_events():
    status = request.args.get("status") if request.args.get("status") in STATUSES else None
    page = _int_arg("page")
    data = get_gateway().list_my_events(status=status, page=page, page_size=PAGE_SIZE)
    size = int(data.get("page_size") or PAGE_SIZE)
    filters = {"status": status} if status else {}
    has_next = page * size < int(data.get("total", 0))
    return render_template(
        "owner_events.html",
        events=data.get("items", []),
        status=status,
        statuses=STATUS_LABELS,
        prev_url=url_for("owner.list_events", page=page - 1, **filters) if page > 1 else None,
        next_url=url_for("owner.list_events", page=page + 1, **filters) if has_next else None,
    )


# --- Creación ---


def _event_form_page(error: str | None = None, status: int = 200):
    return render_template("owner_event_new.html", form=request.form, error=error), status


@bp.get("/events/new")
@owner_only
def new_event_form():
    return _event_form_page()


@bp.post("/events/new")
@owner_only
def create_event():
    form = request.form
    try:
        payload = {
            "title": form.get("title", "").strip(),
            "description": form.get("description", "").strip(),
            "category": form.get("category", "").strip(),
            "starts_at": parse_utc_datetime(form.get("starts_at", ""), "inicio"),
            "ends_at": parse_utc_datetime(form.get("ends_at", ""), "fin"),
            "venue": {
                "name": form.get("venue_name", "").strip(),
                "address": form.get("venue_address", "").strip(),
                "city": form.get("venue_city", "").strip(),
            },
            "participants": parse_participants(form.get("participants", "")),
        }
        if form.get("requires_queue"):
            payload["requires_queue"] = True
    except OwnerFormError as exc:
        return _event_form_page(str(exc), 422)
    try:
        event = get_gateway().create_event(payload)
    except ApiError as exc:
        if exc.status == 422:
            return _event_form_page(_validation_message(exc), 422)
        raise
    flash("Evento creado como borrador. Agregá sus secciones y publicalo.", "success")
    return redirect(url_for(_OWNER_EVENT_ENDPOINT, event_id=event["id"]))


# --- Página del evento propio ---


def _render_event_page(event_id: str, *, status: int = 200, error: str | None = None):
    try:
        event = get_gateway().get_event(event_id)
    except ApiError as exc:
        if exc.status in (404, 422):
            return _event_not_found()
        raise
    html = render_template(
        "owner_event.html",
        event=event,
        sections=event.get("sections", []),
        status_label=STATUS_LABELS.get(event.get("status"), event.get("status")),
        section_types=SECTION_TYPES,
        form=request.form if request.method == "POST" else {},
        error=error,
    )
    return html, status


@bp.get("/events/<event_id>")
@owner_only
def event_page(event_id: str):
    parsed = _event_id(event_id)
    if parsed is None:
        return _event_not_found()
    return _render_event_page(parsed)


# --- Secciones ---


def _section_payload(form) -> dict:
    name = form.get("name", "").strip()
    if not name or len(name) > MAX_NAME:
        raise OwnerFormError(f"Ingresá el nombre de la sección (hasta {MAX_NAME} caracteres).")
    section_type = form.get("section_type", "")
    if section_type not in SECTION_TYPES:
        raise OwnerFormError("Elegí el tipo de sección: numerada o general.")
    payload = {"name": name, "section_type": section_type, "price_cents": parse_price_cents(form.get("price", ""))}
    if section_type == "NUMBERED":
        payload["rows"] = parse_rows(form.get("rows", ""))
    else:
        payload["capacity"] = parse_capacity(form.get("capacity", ""))
    return payload


@bp.post("/events/<event_id>/sections")
@owner_only
def add_section(event_id: str):
    parsed = _event_id(event_id)
    if parsed is None:
        return _event_not_found()
    try:
        payload = _section_payload(request.form)
    except OwnerFormError as exc:
        return _render_event_page(parsed, status=422, error=str(exc))
    try:
        get_gateway().add_section(parsed, payload)
    except ApiError as exc:
        if exc.status in (409, 422):
            return _render_event_page(parsed, status=exc.status, error=_validation_message(exc))
        raise
    flash("Sección agregada.", "success")
    return redirect(url_for(_OWNER_EVENT_ENDPOINT, event_id=parsed))


# --- Publicación ---


@bp.post("/events/<event_id>/publish")
@owner_only
def publish_event(event_id: str):
    parsed = _event_id(event_id)
    if parsed is None:
        return _event_not_found()
    try:
        get_gateway().publish_event(parsed)
    except ApiError as exc:
        if exc.status in (409, 422):
            flash(_validation_message(exc), "error")  # el evento sigue en borrador
            return redirect(url_for(_OWNER_EVENT_ENDPOINT, event_id=parsed))
        raise
    flash("Evento publicado.", "success")
    return redirect(url_for(_OWNER_EVENT_ENDPOINT, event_id=parsed))

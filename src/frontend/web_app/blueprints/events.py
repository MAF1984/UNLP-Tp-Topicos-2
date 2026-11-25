"""Catálogo público: listado, detalle, secciones y mapa de asientos, sin ocupación (spec web-event-browsing).

Para un cliente con sesión el detalle incluye además el formulario de selección de entradas (spec web-ticket-purchase).
"""

from dataclasses import dataclass, field
from itertools import groupby

from flask import Blueprint, render_template, request, url_for

from web_app.deps import get_gateway
from web_app.error_pages import render_error_page
from web_app.errors import ApiError
from web_app.purchase_state import new_idempotency_key
from web_app.session_store import current_user

bp = Blueprint("events", __name__)

PAGE_SIZE = 20
MAX_PAGE = 10_000
STATUS_LABELS = {"DRAFT": "Borrador", "CANCELLED": "Cancelado"}


def _page_param() -> int:
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        return 1
    return page if 1 <= page <= MAX_PAGE else 1


def _filter(name: str) -> str | None:
    return request.args.get(name, "").strip() or None


@bp.get("/")
def list_events():
    page, category, city = _page_param(), _filter("category"), _filter("city")
    data = get_gateway().list_events(page=page, page_size=PAGE_SIZE, category=category, city=city)
    size = int(data.get("page_size") or PAGE_SIZE)
    has_next = page * size < int(data.get("total", 0))
    filters = {name: value for name, value in (("category", category), ("city", city)) if value}
    return render_template(
        "events.html",
        events=data.get("items", []),
        category=category or "",
        city=city or "",
        prev_url=url_for("events.list_events", page=page - 1, **filters) if page > 1 else None,
        next_url=url_for("events.list_events", page=page + 1, **filters) if has_next else None,
    )


def _seat_rows(seats: list[dict]) -> list[dict]:
    """Agrupa por fila (A..Z, AA..) y ordena los asientos de cada fila por número."""
    ordered = sorted(seats, key=lambda s: (len(s["row_label"]), s["row_label"], s["seat_number"]))
    def seat(raw: dict, row: str) -> dict:
        return {"id": raw["id"], "label": f"{row}{raw['seat_number']}", "number": raw["seat_number"]}

    return [
        {"label": row, "seats": [seat(s, row) for s in group]}
        for row, group in groupby(ordered, key=lambda s: s["row_label"])
    ]


@dataclass
class EventLayout:
    """Evento con sus secciones y el mapa de asientos de las numeradas."""

    event: dict
    sections: list[dict] = field(default_factory=list)


def load_layout(event_id: str) -> EventLayout:
    """Lee el evento y los asientos de sus secciones numeradas; un 404 o un id mal formado es 'no encontrado'."""
    gateway = get_gateway()
    event = gateway.get_event(event_id)
    sections = []
    for section in event.get("sections", []):
        rows = []
        if section.get("section_type") == "NUMBERED":
            rows = _seat_rows(gateway.list_seats(event.get("id", event_id), section["id"]))
        sections.append({**section, "rows": rows})
    return EventLayout(event, sections)


def event_not_found():
    message = "El evento que buscás no existe o no está disponible."
    return render_error_page(404, "Evento no encontrado", message)


def render_event_page(
    layout: EventLayout,
    *,
    status: int = 200,
    error: str | None = None,
    selected_seats: frozenset[str] = frozenset(),
    quantities: dict[str, int] | None = None,
    idempotency_key: str | None = None,
):
    user = current_user()
    can_buy = user is not None and user.role == "client"
    html = render_template(
        "event_detail.html",
        event=layout.event,
        sections=layout.sections,
        status_label=STATUS_LABELS.get(layout.event.get("status")),
        user=user,
        can_buy=can_buy,
        error=error,
        selected_seats=selected_seats,
        quantities=quantities or {},
        idempotency_key=(idempotency_key or new_idempotency_key()) if can_buy else None,
    )
    return html, status


@bp.get("/events/<event_id>")
def detail(event_id: str):
    try:
        layout = load_layout(event_id)
    except ApiError as exc:
        if exc.status in (404, 422):  # inexistente, no visible o con un id mal formado
            return event_not_found()
        raise
    return render_event_page(layout)

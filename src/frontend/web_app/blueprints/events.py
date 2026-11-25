"""Catálogo público: listado, detalle, secciones y mapa de asientos, sin ocupación (spec web-event-browsing)."""

from itertools import groupby

from flask import Blueprint, render_template, request, url_for

from web_app.deps import get_gateway
from web_app.error_pages import render_error_page
from web_app.errors import ApiError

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
    return [
        {"label": row, "seats": [{"label": f"{row}{s['seat_number']}"} for s in group]}
        for row, group in groupby(ordered, key=lambda s: s["row_label"])
    ]


@bp.get("/events/<event_id>")
def detail(event_id: str):
    gateway = get_gateway()
    try:
        event = gateway.get_event(event_id)
    except ApiError as exc:
        if exc.status in (404, 422):  # inexistente, no visible o con un id mal formado
            message = "El evento que buscás no existe o no está disponible."
            return render_error_page(404, "Evento no encontrado", message)
        raise
    sections = []
    for section in event.get("sections", []):
        rows = []
        if section.get("section_type") == "NUMBERED":
            rows = _seat_rows(gateway.list_seats(event.get("id", event_id), section["id"]))
        sections.append({**section, "rows": rows})
    return render_template(
        "event_detail.html", event=event, sections=sections, status_label=STATUS_LABELS.get(event.get("status"))
    )

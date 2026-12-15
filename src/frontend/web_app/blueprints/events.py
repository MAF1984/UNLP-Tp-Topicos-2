"""Catálogo público: listado, búsqueda FTS, detalle, secciones y disponibilidad real (spec web-event-browsing).

Para un cliente con sesión el detalle incluye además el formulario de selección de entradas (spec web-ticket-purchase)
y el acceso a la sala de espera virtual cuando `requires_queue` está activo (spec web-waiting-room).
"""

import contextlib
from dataclasses import dataclass, field
from itertools import groupby

from flask import Blueprint, redirect, render_template, request, session, url_for

from web_app.deps import get_gateway
from web_app.error_pages import render_error_page
from web_app.errors import ApiError
from web_app.purchase_state import new_idempotency_key
from web_app.session_store import current_user

bp = Blueprint("events", __name__)
_LIST_EVENTS_ENDPOINT = "events.list_events"

PAGE_SIZE = 20
MAX_PAGE = 10_000
FACET_PAGE_SIZE = 100  # máximo que admite `GET /events`
FACET_MAX_PAGES = 10
STATUS_LABELS = {"DRAFT": "Borrador", "CANCELLED": "Cancelado"}
SORT_OPTIONS = (("", "Automático"), ("relevance", "Relevancia"), ("date", "Próxima fecha"))
_VALID_SORTS = frozenset({"relevance", "date"})
DEFAULT_CATEGORIES = (
    "Comedia",
    "Deportes",
    "Electronica",
    "Folclore",
    "Gastronomia",
    "Infantil",
    "Jazz",
    "Musica",
    "Rock",
    "Tango",
    "Teatro",
    "Urbano",
)
DEFAULT_CITIES = ("CABA", "Córdoba", "La Plata", "Mendoza", "Rosario")


def _facet_options(defaults: tuple[str, ...], extracted: list[str], selected: str | None) -> list[str]:
    values = set(defaults)
    for item in extracted:
        cleaned = item.strip()
        if cleaned:
            values.add(cleaned)
    if selected:
        values.add(selected)
    return sorted(values, key=str.casefold)


def _load_facet_events_safe() -> list[dict]:
    """Eventos publicados, sin filtros, para armar los desplegables; ante un fallo devuelve lo que haya juntado."""
    events: list[dict] = []
    try:
        for page in range(1, FACET_MAX_PAGES + 1):
            data = get_gateway().list_events(page=page, page_size=FACET_PAGE_SIZE)
            events.extend(data.get("items") or [])
            if page * FACET_PAGE_SIZE >= int(data.get("total", 0)):
                break
    except Exception:
        return events
    return events


def _filter_options(
    shown: list[dict], is_whole_catalog: bool, category: str | None, city: str | None
) -> tuple[list[str], list[str]]:
    """Opciones de los desplegables de categoría y ciudad, a partir de todos los eventos publicados."""
    events = shown if is_whole_catalog else [*shown, *_load_facet_events_safe()]
    categories = [str(ev.get("category") or "") for ev in events]
    cities = [str((ev.get("venue") or {}).get("city") or "") for ev in events]
    return (
        _facet_options(DEFAULT_CATEGORIES, categories, category),
        _facet_options(DEFAULT_CITIES, cities, city),
    )


def _page_param() -> int:
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        return 1
    return page if 1 <= page <= MAX_PAGE else 1


def _filter(name: str) -> str | None:
    return request.args.get(name, "").strip() or None


def _date_to_iso(raw: str | None) -> str | None:
    if not raw:
        return None
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        return f"{raw}T00:00:00Z"
    return raw


def _load_recommendations_safe(query: str | None) -> tuple[list[dict], bool]:
    """Obtiene recomendaciones del Gateway; si el servicio falla o excede timeout, degrada silenciosamente."""
    try:
        res = get_gateway().get_recommendations(q=query, limit=5)
        if isinstance(res, dict):
            return list(res.get("items") or []), bool(res.get("degraded", False))
    except Exception:
        return [], True
    return [], False


def _load_personalization_pref_safe(user) -> bool | None:
    if user is None:
        return None
    try:
        pref = get_gateway().get_recommendation_preferences()
        if isinstance(pref, dict) and "personalization_enabled" in pref:
            return bool(pref["personalization_enabled"])
    except Exception:
        return None
    return None


def _fetch_catalog_page(
    *,
    page: int,
    search_q: str | None,
    category: str | None,
    city: str | None,
    date_from: str | None,
    date_to: str | None,
    sort: str | None,
) -> dict:
    gateway = get_gateway()
    if search_q or date_from or date_to or sort:
        return gateway.search_events(
            q=search_q,
            category=category,
            city=city,
            date_from=_date_to_iso(date_from),
            date_to=_date_to_iso(date_to),
            sort=sort,
            page=page,
            page_size=PAGE_SIZE,
        )
    return gateway.list_events(page=page, page_size=PAGE_SIZE, category=category, city=city)


@bp.get("/")
def list_events():
    page = _page_param()
    category = _filter("category")
    city = _filter("city")
    query = _filter("q")
    search_q = _filter("search_q")
    date_from = _filter("from")
    date_to = _filter("to")
    raw_sort = _filter("sort")
    sort = raw_sort if raw_sort in _VALID_SORTS else None

    data = _fetch_catalog_page(
        page=page,
        search_q=search_q,
        category=category,
        city=city,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
    )
    size = int(data.get("page_size") or PAGE_SIZE)
    total = int(data.get("total", 0))
    has_next = page * size < total
    filters = {
        name: value
        for name, value in (
            ("search_q", search_q),
            ("category", category),
            ("city", city),
            ("from", date_from),
            ("to", date_to),
            ("sort", sort),
        )
        if value
    }
    user = current_user()
    recommendations, reco_degraded = _load_recommendations_safe(query)
    personalization_enabled = _load_personalization_pref_safe(user)
    items = data.get("items", [])
    # Si lo mostrado ya es todo el catálogo no hace falta volver a pedirlo
    is_whole_catalog = not filters and page == 1 and total <= len(items)
    category_options, city_options = _filter_options(items, is_whole_catalog, category, city)
    return render_template(
        "events.html",
        events=items,
        total=total,
        search_q=search_q or "",
        category=category or "",
        city=city or "",
        category_options=category_options,
        city_options=city_options,
        date_from=date_from or "",
        date_to=date_to or "",
        sort=sort or "",
        sort_options=SORT_OPTIONS,
        has_filters=bool(filters),
        query=query or "",
        recommendations=recommendations,
        reco_degraded=reco_degraded,
        personalization_enabled=personalization_enabled,
        user=user,
        prev_url=url_for(_LIST_EVENTS_ENDPOINT, page=page - 1, **filters) if page > 1 else None,
        next_url=url_for(_LIST_EVENTS_ENDPOINT, page=page + 1, **filters) if has_next else None,
    )


@bp.post("/recommendations/preferences")
def toggle_recommendation_preferences():
    if current_user() is None:
        return redirect(url_for("auth.login_form"))
    enabled = request.form.get("personalization_enabled", "").lower() in {"1", "true", "on", "yes"}
    with contextlib.suppress(ApiError):
        get_gateway().update_recommendation_preferences(enabled)
    return redirect(url_for(_LIST_EVENTS_ENDPOINT))


@bp.post("/recommendations/preferences/history/delete")
def clear_recommendation_history():
    if current_user() is None:
        return redirect(url_for("auth.login_form"))
    with contextlib.suppress(ApiError):
        get_gateway().delete_recommendation_history()
    return redirect(url_for(_LIST_EVENTS_ENDPOINT))


def _seat_rows(seats: list[dict], unavailable_ids: frozenset[str] = frozenset()) -> list[dict]:
    """Agrupa por fila (A..Z, AA..) y ordena los asientos de cada fila por número."""
    ordered = sorted(seats, key=lambda s: (len(s["row_label"]), s["row_label"], s["seat_number"]))

    def seat(raw: dict, row: str) -> dict:
        return {
            "id": raw["id"],
            "label": f"{row}{raw['seat_number']}",
            "number": raw["seat_number"],
            "unavailable": raw["id"] in unavailable_ids,
        }

    return [
        {"label": row, "seats": [seat(s, row) for s in group]}
        for row, group in groupby(ordered, key=lambda s: s["row_label"])
    ]


def _load_availability_safe(gateway, event: dict, event_id: str) -> dict[str, dict] | None:
    """Consulta disponibilidad real en Ticketing; ante 404/503 o evento no publicado degrada silenciosamente."""
    if event.get("status") != "PUBLISHED":
        return None
    try:
        data = gateway.get_availability(event.get("id", event_id), include_seats=True)
    except ApiError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        return None
    return {str(sec["section_id"]): sec for sec in data["sections"] if sec.get("section_id")}


@dataclass
class EventLayout:
    """Evento con sus secciones, mapa de asientos y disponibilidad real opcional."""

    event: dict
    sections: list[dict] = field(default_factory=list)
    has_availability: bool = False


def load_layout(event_id: str) -> EventLayout:
    """Lee el evento, sus asientos y (si está publicado) su disponibilidad real en Ticketing."""
    gateway = get_gateway()
    event = gateway.get_event(event_id)
    availability = _load_availability_safe(gateway, event, event_id)
    sections = []
    for section in event.get("sections", []):
        sec_avail = availability.get(str(section["id"])) if availability else None
        rows = []
        if section.get("section_type") == "NUMBERED":
            unavail = frozenset(sec_avail.get("unavailable_seat_ids") or []) if sec_avail else frozenset()
            rows = _seat_rows(gateway.list_seats(event.get("id", event_id), section["id"]), unavail)
        available = int(sec_avail["available"]) if sec_avail and "available" in sec_avail else None
        max_order = int(section.get("max_per_order") or section.get("capacity") or 1)
        effective_max = min(max_order, available) if available is not None else max_order
        sections.append({**section, "rows": rows, "available": available, "effective_max": effective_max})
    return EventLayout(event, sections, has_availability=availability is not None)


def event_not_found():
    message = "El evento que buscás no existe o no está disponible."
    return render_error_page(404, "Evento no encontrado", message)


def _has_admission_token(event_id: str) -> bool:
    tokens = session.get("admission_tokens")
    if not isinstance(tokens, dict):
        return False
    entry = tokens.get(event_id)
    return bool(isinstance(entry, dict) and entry.get("token"))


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
    event_id = str(layout.event.get("id", ""))
    requires_queue = bool(layout.event.get("requires_queue"))
    has_admission = _has_admission_token(event_id) if can_buy and requires_queue else False
    html = render_template(
        "event_detail.html",
        event=layout.event,
        sections=layout.sections,
        has_availability=layout.has_availability,
        requires_queue=requires_queue,
        has_admission=has_admission,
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

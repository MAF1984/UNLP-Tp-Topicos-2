"""Panel de administración `/admin`: devoluciones y gestión de usuarios (spec web-admin-panel & ADR 015)."""

import contextlib
import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for

from web_app.access import role_required
from web_app.deps import get_gateway
from web_app.errors import ApiError, friendly_message

bp = Blueprint("admin", __name__, url_prefix="/admin")

ADMIN_PANEL_ENDPOINT = "admin.panel"
PAGE_SIZE = 20
DEFAULT_REFUND_STATUS = "REQUESTED"
ALL_STATUS = "ALL"
REFUND_STATUS_OPTIONS = (
    (DEFAULT_REFUND_STATUS, "Pendientes"),
    ("REFUND_IN_PROGRESS", "En progreso"),
    ("COMPLETED", "Completadas"),
    ("REJECTED", "Rechazadas"),
    ("FAILED", "Fallidas"),
    (ALL_STATUS, "Todas"),
)
REFUND_KIND_LABELS = {
    "CUSTOMER_REQUEST": "Solicitud de cliente",
    "EVENT_CANCELLED": "Evento cancelado",
    "LATE_PAYMENT": "Pago tardío",
}
_VALID_STATUS_KEYS = frozenset(code for code, _ in REFUND_STATUS_OPTIONS)
MANAGED_ROLES = (
    ("client", "Cliente"),
    ("event_owner", "Organizador"),
    ("admin", "Administrador"),
)
_VALID_ROLES = frozenset(code for code, _ in MANAGED_ROLES)
_HANDLED_API_STATUSES = frozenset({404, 409, 422})


def _parse_uuid(raw: str) -> str | None:
    cleaned = raw.strip()
    try:
        return str(uuid.UUID(cleaned))
    except ValueError:
        return None


def _parse_page(raw: str | None) -> int:
    try:
        value = int(raw or "1")
    except ValueError:
        return 1
    return value if value >= 1 else 1


def _parse_status_filter(raw: str | None) -> str:
    candidate = (raw or DEFAULT_REFUND_STATUS).strip().upper()
    return candidate if candidate in _VALID_STATUS_KEYS else DEFAULT_REFUND_STATUS


def _parse_role_filter(raw: str | None) -> str | None:
    candidate = (raw or "").strip()
    return candidate if candidate in _VALID_ROLES else None


def _parse_bool(raw: str | None) -> bool | None:
    value = (raw or "").strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def _flash_api_error(exc: ApiError) -> None:
    if exc.status not in _HANDLED_API_STATUSES:
        raise exc
    flash(friendly_message(exc), "error")


def _panel_url(
    *,
    status_filter: str,
    page: int,
    selected_user_id: str,
    user_q: str,
    user_role: str,
    user_page: int,
) -> str:
    params: dict[str, object] = {"status": status_filter, "page": page}
    if selected_user_id:
        params["user_id"] = selected_user_id
    if user_q:
        params["user_q"] = user_q
    if user_role:
        params["user_role"] = user_role
    if user_page > 1:
        params["user_page"] = user_page
    return url_for(ADMIN_PANEL_ENDPOINT, **params)


def _resolve_event_titles(gateway, refunds: list[dict]) -> dict[str, str]:
    titles: dict[str, str] = {}
    unique_ids = {str(item["event_id"]) for item in refunds if item.get("event_id")}
    for event_id in unique_ids:
        with contextlib.suppress(ApiError):
            event = gateway.get_event(event_id)
            if isinstance(event, dict) and event.get("title"):
                titles[event_id] = str(event["title"])
    return titles


def _resolve_user_emails(gateway, users: list[dict], refunds: list[dict]) -> dict[str, str]:
    emails = {str(u["id"]): str(u["email"]) for u in users if u.get("id") and u.get("email")}
    missing = sorted({str(item["user_id"]) for item in refunds if item.get("user_id")} - set(emails))
    if not missing:
        return emails
    with contextlib.suppress(ApiError):
        directory = gateway.list_admin_users(ids=missing[:50], page=1, page_size=50)
        for u in (directory or {}).get("items") or []:
            if u.get("id") and u.get("email"):
                emails[str(u["id"])] = str(u["email"])
    return emails


@bp.get("")
@role_required("admin")
def panel():
    gateway = get_gateway()
    status_filter = _parse_status_filter(request.args.get("status"))
    page = _parse_page(request.args.get("page"))
    api_status = None if status_filter == ALL_STATUS else status_filter
    selected_user_id = _parse_uuid(request.args.get("user_id", "")) or ""
    user_q = request.args.get("user_q", "").strip()
    user_role = _parse_role_filter(request.args.get("user_role")) or ""
    user_page = _parse_page(request.args.get("user_page"))

    refund_page = gateway.list_refunds(status=api_status, page=page, page_size=PAGE_SIZE)
    items = refund_page.get("items") or []
    total = int(refund_page.get("total") or 0)

    users_page = {"items": [], "total": 0}
    with contextlib.suppress(ApiError):
        users_page = gateway.list_admin_users(
            q=user_q or None,
            role=user_role or None,
            page=user_page,
            page_size=PAGE_SIZE,
        )
    users = users_page.get("items") or []
    users_total = int(users_page.get("total") or 0)

    event_titles = _resolve_event_titles(gateway, items)
    user_emails = _resolve_user_emails(gateway, users, items)

    common = {
        "status_filter": status_filter,
        "selected_user_id": selected_user_id,
        "user_q": user_q,
        "user_role": user_role,
    }
    prev_url = _panel_url(**common, page=page - 1, user_page=user_page) if page > 1 else None
    next_url = _panel_url(**common, page=page + 1, user_page=user_page) if page * PAGE_SIZE < total else None
    user_prev_url = _panel_url(**common, page=page, user_page=user_page - 1) if user_page > 1 else None
    user_next_url = (
        _panel_url(**common, page=page, user_page=user_page + 1) if user_page * PAGE_SIZE < users_total else None
    )

    return render_template(
        "admin.html",
        refunds=items,
        total=total,
        page=page,
        status_filter=status_filter,
        status_options=REFUND_STATUS_OPTIONS,
        kind_labels=REFUND_KIND_LABELS,
        event_titles=event_titles,
        user_emails=user_emails,
        users=users,
        users_total=users_total,
        user_q=user_q,
        user_role=user_role,
        user_prev_url=user_prev_url,
        user_next_url=user_next_url,
        managed_roles=MANAGED_ROLES,
        selected_user_id=selected_user_id,
        prev_url=prev_url,
        next_url=next_url,
    )


@bp.post("/refunds/<refund_id>/approve")
@role_required("admin")
def approve_refund(refund_id: str):
    valid_id = _parse_uuid(refund_id)
    if not valid_id:
        flash("El identificador de devolución debe ser un UUID válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    note = request.form.get("note", "").strip() or None
    try:
        get_gateway().approve_refund(valid_id, note=note)
    except ApiError as exc:
        _flash_api_error(exc)
    else:
        flash("Devolución aprobada y enviada a procesamiento.", "success")
    return redirect(url_for(ADMIN_PANEL_ENDPOINT))


@bp.post("/refunds/<refund_id>/reject")
@role_required("admin")
def reject_refund(refund_id: str):
    valid_id = _parse_uuid(refund_id)
    if not valid_id:
        flash("El identificador de devolución debe ser un UUID válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("Indicá un motivo para rechazar la devolución.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    try:
        get_gateway().reject_refund(valid_id, reason=reason)
    except ApiError as exc:
        _flash_api_error(exc)
    else:
        flash("Devolución rechazada. Las entradas siguen vigentes.", "success")
    return redirect(url_for(ADMIN_PANEL_ENDPOINT))


@bp.post("/users/role")
@role_required("admin")
def update_user_role():
    user_id = _parse_uuid(request.form.get("user_id", ""))
    role = request.form.get("role", "").strip()
    if not user_id:
        flash("El identificador de usuario debe ser un UUID válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    if role not in _VALID_ROLES:
        flash("Elegí un rol válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    try:
        get_gateway().update_user_role(user_id, role)
    except ApiError as exc:
        _flash_api_error(exc)
    else:
        flash(f"Rol actualizado correctamente para el usuario {user_id}.", "success")
    return redirect(url_for(ADMIN_PANEL_ENDPOINT))


@bp.post("/users/status")
@role_required("admin")
def update_user_status():
    user_id = _parse_uuid(request.form.get("user_id", ""))
    is_active = _parse_bool(request.form.get("is_active"))
    if not user_id:
        flash("El identificador de usuario debe ser un UUID válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    if is_active is None:
        flash("Indicá un estado de cuenta válido.", "error")
        return redirect(url_for(ADMIN_PANEL_ENDPOINT))
    try:
        get_gateway().update_user_status(user_id, is_active=is_active)
    except ApiError as exc:
        _flash_api_error(exc)
    else:
        estado = "habilitado" if is_active else "deshabilitado"
        flash(f"Estado actualizado: el usuario {user_id} quedó {estado}.", "success")
    return redirect(url_for(ADMIN_PANEL_ENDPOINT))

"""Panel de administración `/admin`: devoluciones y gestión de usuarios (spec web-admin-panel & ADR 015)."""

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


def _panel_url(status_filter: str, page: int, selected_user_id: str) -> str:
    params: dict[str, object] = {"status": status_filter, "page": page}
    if selected_user_id:
        params["user_id"] = selected_user_id
    return url_for(ADMIN_PANEL_ENDPOINT, **params)


@bp.get("")
@role_required("admin")
def panel():
    status_filter = _parse_status_filter(request.args.get("status"))
    page = _parse_page(request.args.get("page"))
    api_status = None if status_filter == ALL_STATUS else status_filter
    raw_user_id = request.args.get("user_id", "").strip()
    selected_user_id = _parse_uuid(raw_user_id) or ""

    refund_page = get_gateway().list_refunds(status=api_status, page=page, page_size=PAGE_SIZE)
    items = refund_page.get("items") or []
    total = int(refund_page.get("total") or 0)
    prev_url = _panel_url(status_filter, page - 1, selected_user_id) if page > 1 else None
    next_url = _panel_url(status_filter, page + 1, selected_user_id) if page * PAGE_SIZE < total else None

    return render_template(
        "admin.html",
        refunds=items,
        total=total,
        page=page,
        status_filter=status_filter,
        status_options=REFUND_STATUS_OPTIONS,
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

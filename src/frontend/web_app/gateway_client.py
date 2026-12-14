"""Adaptador `httpx` del puerto del Gateway: X-Request-ID, token de la sesión, timeouts y errores normalizados."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from web_app.errors import ApiError, normalize_error, transport_error
from web_app.ports import GatewayPort

_IDEMPOTENCY_HEADER = "Idempotency-Key"


@dataclass(frozen=True)
class CallContext:
    """Identidad de la llamada en curso: el request de la web, traceparent y, si hay sesión, su access token."""

    request_id: str
    access_token: str | None = None
    traceparent: str | None = None


def _seg(value: str) -> str:
    """Codifica un id para usarlo como segmento de path (un id no puede salirse de la ruta prevista)."""
    return quote(str(value), safe="")


class HttpxGatewayClient(GatewayPort):
    """Sin reintentos automáticos: una operación que modifica estado no se repite a ciegas (ADR 002)."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float,
        context_provider: Callable[[], CallContext],
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self._context_provider = context_provider
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        authenticated: bool = True,
    ) -> Any:
        context = self._context_provider()
        outgoing = {"X-Request-ID": context.request_id, **(headers or {})}
        if context.traceparent:
            outgoing["traceparent"] = context.traceparent
        if authenticated and context.access_token:
            outgoing["Authorization"] = f"Bearer {context.access_token}"
        query = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = self._http.request(method, path, params=query or None, json=json_body, headers=outgoing)
        except httpx.HTTPError as exc:  # incluye timeouts y errores de conexión
            raise transport_error(exc, context.request_id) from exc

        if response.status_code >= 300:
            raise normalize_error(response.status_code, response.headers, response.content, context.request_id)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError(
                502, "UNEXPECTED_RESPONSE", "El Gateway devolvió una respuesta que no es JSON.", context.request_id
            ) from exc

    # --- Identity ---
    def register(self, email, password, role):
        body = {"email": email, "password": password, "role": role}
        return self._request("POST", "/auth/register", json_body=body, authenticated=False)

    def login(self, email, password):
        body = {"email": email, "password": password}
        return self._request("POST", "/auth/login", json_body=body, authenticated=False)

    def refresh(self, refresh_token):
        body = {"refresh_token": refresh_token}
        return self._request("POST", "/auth/refresh", json_body=body, authenticated=False)

    def logout(self, refresh_token):
        self._request("POST", "/auth/logout", json_body={"refresh_token": refresh_token})

    def me(self):
        return self._request("GET", "/auth/me")

    # --- Catalog ---
    def list_events(self, page=1, page_size=20, category=None, city=None):
        params = {"page": page, "page_size": page_size, "category": category, "city": city}
        return self._request("GET", "/events", params=params)

    def search_events(
        self,
        *,
        q=None,
        category=None,
        city=None,
        date_from=None,
        date_to=None,
        sort=None,
        page=1,
        page_size=20,
    ):
        params = {
            "q": q,
            "category": category,
            "city": city,
            "from": date_from,
            "to": date_to,
            "sort": sort,
            "page": page,
            "page_size": page_size,
        }
        return self._request("GET", "/events/search", params=params)

    def get_event(self, event_id):
        return self._request("GET", f"/events/{_seg(event_id)}")

    def list_sections(self, event_id):
        return self._request("GET", f"/events/{_seg(event_id)}/sections")

    def list_seats(self, event_id, section_id):
        return self._request("GET", f"/events/{_seg(event_id)}/sections/{_seg(section_id)}/seats")

    def list_my_events(self, status=None, page=1, page_size=20):
        return self._request("GET", "/events/mine", params={"status": status, "page": page, "page_size": page_size})

    def create_event(self, payload):
        return self._request("POST", "/events", json_body=payload)

    def add_section(self, event_id, payload):
        return self._request("POST", f"/events/{_seg(event_id)}/sections", json_body=payload)

    def publish_event(self, event_id):
        return self._request("POST", f"/events/{_seg(event_id)}/publish")

    # --- Ticketing ---
    def get_availability(self, event_id, *, include_seats=True):
        params = {"include": "seats"} if include_seats else None
        return self._request("GET", f"/events/{_seg(event_id)}/availability", params=params)

    def create_hold(self, payload, idempotency_key, *, admission_token=None):
        headers = {_IDEMPOTENCY_HEADER: idempotency_key}
        if admission_token:
            headers["X-Admission-Token"] = admission_token
        return self._request("POST", "/holds", json_body=payload, headers=headers)

    def release_hold(self, hold_id, version, idempotency_key=None):
        headers = {"If-Match": str(version)}
        if idempotency_key:
            headers[_IDEMPOTENCY_HEADER] = idempotency_key
        return self._request("DELETE", f"/holds/{_seg(hold_id)}", headers=headers)

    def create_order(self, hold_id, idempotency_key):
        return self._request(
            "POST", "/orders", json_body={"hold_id": hold_id}, headers={_IDEMPOTENCY_HEADER: idempotency_key}
        )

    def list_orders(self, page=1, page_size=20):
        return self._request("GET", "/orders", params={"page": page, "page_size": page_size})

    def get_order(self, order_id):
        return self._request("GET", f"/orders/{_seg(order_id)}")

    def create_refund(self, order_id, reason, idempotency_key):
        return self._request(
            "POST",
            "/refunds",
            json_body={"order_id": order_id, "reason": reason},
            headers={_IDEMPOTENCY_HEADER: idempotency_key},
        )

    def list_refunds(self, status=None, page=1, page_size=20):
        return self._request("GET", "/refunds", params={"status": status, "page": page, "page_size": page_size})

    def approve_refund(self, refund_id, note=None):
        body = {"note": note} if note else {}
        return self._request("POST", f"/refunds/{_seg(refund_id)}/approve", json_body=body)

    def reject_refund(self, refund_id, reason):
        return self._request("POST", f"/refunds/{_seg(refund_id)}/reject", json_body={"reason": reason})

    # --- Identity: administración ---
    def list_admin_users(self, *, q=None, role=None, ids=None, page=1, page_size=20):
        params = {
            "q": q,
            "role": role,
            "ids": ",".join(ids) if ids else None,
            "page": page,
            "page_size": page_size,
        }
        return self._request("GET", "/admin/users", params=params)

    def update_user_role(self, user_id, role):
        return self._request("PATCH", f"/admin/users/{_seg(user_id)}/role", json_body={"role": role})

    def update_user_status(self, user_id, is_active):
        return self._request("PATCH", f"/admin/users/{_seg(user_id)}/status", json_body={"is_active": bool(is_active)})

    # --- Waiting Room ---
    def join_waiting_room(self, event_id):
        return self._request("POST", f"/waiting-room/events/{_seg(event_id)}/join")

    def get_waiting_room_position(self, event_id):
        return self._request("GET", f"/waiting-room/events/{_seg(event_id)}/position")

    def leave_waiting_room(self, event_id):
        self._request("DELETE", f"/waiting-room/events/{_seg(event_id)}/position")

    # --- Recommendation ---
    def get_recommendations(self, q=None, limit=5):
        params: dict[str, Any] = {"limit": limit}
        if q:
            params["q"] = q
        return self._request("GET", "/recommendations", params=params)

    def get_recommendation_preferences(self):
        return self._request("GET", "/recommendations/preferences")

    def update_recommendation_preferences(self, personalization_enabled):
        return self._request(
            "PATCH",
            "/recommendations/preferences",
            json_body={"personalization_enabled": bool(personalization_enabled)},
        )

    def delete_recommendation_history(self):
        return self._request("DELETE", "/recommendations/preferences/history")

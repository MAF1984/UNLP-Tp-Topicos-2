"""Gateway simulado para los tests: implementa el puerto y registra las llamadas."""

from collections.abc import Callable
from typing import Any

from web_app.ports import GatewayPort


class FakeGateway(GatewayPort):
    """`responses[nombre]` puede ser un valor, una excepción (se levanta) o un callable que recibe los argumentos."""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses: dict[str, Any] = dict(responses or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def calls_to(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for called, kwargs in self.calls if called == name]

    def _call(self, name: str, **kwargs: Any) -> Any:
        self.calls.append((name, kwargs))
        if name not in self.responses:
            raise AssertionError(f"FakeGateway: respuesta no configurada para {name!r}")
        response = self.responses[name]
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, Callable):
            return response(**kwargs)
        return response

    def register(self, email, password, role):
        return self._call("register", email=email, password=password, role=role)

    def login(self, email, password):
        return self._call("login", email=email, password=password)

    def refresh(self, refresh_token):
        return self._call("refresh", refresh_token=refresh_token)

    def logout(self, refresh_token):
        return self._call("logout", refresh_token=refresh_token)

    def me(self):
        return self._call("me")

    def list_events(self, page=1, page_size=20, category=None, city=None):
        return self._call("list_events", page=page, page_size=page_size, category=category, city=city)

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
        return self._call(
            "search_events",
            q=q,
            category=category,
            city=city,
            date_from=date_from,
            date_to=date_to,
            sort=sort,
            page=page,
            page_size=page_size,
        )

    def get_event(self, event_id):
        return self._call("get_event", event_id=event_id)

    def list_sections(self, event_id):
        return self._call("list_sections", event_id=event_id)

    def list_seats(self, event_id, section_id):
        return self._call("list_seats", event_id=event_id, section_id=section_id)

    def list_my_events(self, status=None, page=1, page_size=20):
        return self._call("list_my_events", status=status, page=page, page_size=page_size)

    def create_event(self, payload):
        return self._call("create_event", payload=payload)

    def add_section(self, event_id, payload):
        return self._call("add_section", event_id=event_id, payload=payload)

    def publish_event(self, event_id):
        return self._call("publish_event", event_id=event_id)

    def get_availability(self, event_id, *, include_seats=True):
        if "get_availability" not in self.responses:
            return None
        return self._call("get_availability", event_id=event_id, include_seats=include_seats)

    def create_hold(self, payload, idempotency_key, *, admission_token=None):
        kwargs: dict[str, Any] = {"payload": payload, "idempotency_key": idempotency_key}
        if admission_token is not None:
            kwargs["admission_token"] = admission_token
        return self._call("create_hold", **kwargs)

    def release_hold(self, hold_id, version, idempotency_key=None):
        return self._call("release_hold", hold_id=hold_id, version=version, idempotency_key=idempotency_key)

    def create_order(self, hold_id, idempotency_key):
        return self._call("create_order", hold_id=hold_id, idempotency_key=idempotency_key)

    def list_orders(self, page=1, page_size=20):
        if "list_orders" not in self.responses:
            return None
        return self._call("list_orders", page=page, page_size=page_size)

    def get_order(self, order_id):
        return self._call("get_order", order_id=order_id)

    def create_refund(self, order_id, reason, idempotency_key):
        return self._call("create_refund", order_id=order_id, reason=reason, idempotency_key=idempotency_key)

    def list_refunds(self, status=None, page=1, page_size=20):
        if "list_refunds" not in self.responses:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        return self._call("list_refunds", status=status, page=page, page_size=page_size)

    def approve_refund(self, refund_id, note=None):
        return self._call("approve_refund", refund_id=refund_id, note=note)

    def reject_refund(self, refund_id, reason):
        return self._call("reject_refund", refund_id=refund_id, reason=reason)

    def list_admin_users(self, *, q=None, role=None, ids=None, page=1, page_size=20):
        if "list_admin_users" not in self.responses:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        kwargs: dict[str, Any] = {"q": q, "role": role, "page": page, "page_size": page_size}
        if ids is not None:
            kwargs["ids"] = ids
        return self._call("list_admin_users", **kwargs)

    def update_user_role(self, user_id, role):
        return self._call("update_user_role", user_id=user_id, role=role)

    def update_user_status(self, user_id, is_active):
        return self._call("update_user_status", user_id=user_id, is_active=is_active)

    def join_waiting_room(self, event_id):
        return self._call("join_waiting_room", event_id=event_id)

    def get_waiting_room_position(self, event_id):
        return self._call("get_waiting_room_position", event_id=event_id)

    def leave_waiting_room(self, event_id):
        return self._call("leave_waiting_room", event_id=event_id)

    def get_recommendations(self, q=None, limit=5):
        if "get_recommendations" not in self.responses:
            return {"items": [], "personalized": False, "degraded": False, "strategy": "popularity"}
        return self._call("get_recommendations", q=q, limit=limit)

    def get_recommendation_preferences(self):
        if "get_recommendation_preferences" not in self.responses:
            return {"user_id": "u-1", "personalization_enabled": True, "updated_at": "2026-12-12T00:00:00+00:00"}
        return self._call("get_recommendation_preferences")

    def update_recommendation_preferences(self, personalization_enabled):
        return self._call("update_recommendation_preferences", personalization_enabled=personalization_enabled)

    def delete_recommendation_history(self):
        return self._call("delete_recommendation_history")

"""Puerto del API Gateway: lo único que la web conoce del backend (los tests lo sustituyen con un fake)."""

from abc import ABC, abstractmethod
from typing import Any


class GatewayPort(ABC):
    """Operaciones del Gateway que usa ByteTicket. Devuelven el JSON de la respuesta o levantan `ApiError`.

    La identidad (X-Request-ID y access token de la sesión) la resuelve cada adaptador; las operaciones de
    autenticación (`register`, `login`, `refresh`) nunca envían credenciales.
    """

    # --- Identity ---
    @abstractmethod
    def register(self, email: str, password: str, role: str) -> Any: ...

    @abstractmethod
    def login(self, email: str, password: str) -> Any: ...

    @abstractmethod
    def refresh(self, refresh_token: str) -> Any: ...

    @abstractmethod
    def logout(self, refresh_token: str) -> None: ...

    @abstractmethod
    def me(self) -> Any: ...

    # --- Catalog: lectura pública (con sesión también se envía el token) ---
    @abstractmethod
    def list_events(
        self, page: int = 1, page_size: int = 20, category: str | None = None, city: str | None = None
    ) -> Any: ...

    @abstractmethod
    def get_event(self, event_id: str) -> Any: ...

    @abstractmethod
    def list_sections(self, event_id: str) -> Any: ...

    @abstractmethod
    def list_seats(self, event_id: str, section_id: str) -> Any: ...

    # --- Catalog: gestión del owner ---
    @abstractmethod
    def list_my_events(self, status: str | None = None, page: int = 1, page_size: int = 20) -> Any: ...

    @abstractmethod
    def create_event(self, payload: dict) -> Any: ...

    @abstractmethod
    def add_section(self, event_id: str, payload: dict) -> Any: ...

    @abstractmethod
    def publish_event(self, event_id: str) -> Any: ...

    # --- Ticketing ---
    @abstractmethod
    def create_hold(self, payload: dict, idempotency_key: str) -> Any: ...

    @abstractmethod
    def release_hold(self, hold_id: str, version: int, idempotency_key: str | None = None) -> Any: ...

    @abstractmethod
    def create_order(self, hold_id: str, idempotency_key: str) -> Any: ...

    @abstractmethod
    def get_order(self, order_id: str) -> Any: ...

    @abstractmethod
    def create_refund(self, order_id: str, reason: str, idempotency_key: str) -> Any: ...

    @abstractmethod
    def list_refunds(self, status: str | None = None, page: int = 1, page_size: int = 20) -> Any: ...

    @abstractmethod
    def approve_refund(self, refund_id: str, note: str | None = None) -> Any: ...

    @abstractmethod
    def reject_refund(self, refund_id: str, reason: str) -> Any: ...

    # --- Identity: administración ---
    @abstractmethod
    def update_user_role(self, user_id: str, role: str) -> Any: ...

    @abstractmethod
    def update_user_status(self, user_id: str, is_active: bool) -> Any: ...

    # --- Recommendation (ADR 007 rev. 2) ---
    @abstractmethod
    def get_recommendations(self, q: str | None = None, limit: int = 5) -> Any: ...

    @abstractmethod
    def get_recommendation_preferences(self) -> Any: ...

    @abstractmethod
    def update_recommendation_preferences(self, personalization_enabled: bool) -> Any: ...

    @abstractmethod
    def delete_recommendation_history(self) -> Any: ...

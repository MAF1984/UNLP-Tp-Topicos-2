from dataclasses import dataclass
from enum import StrEnum


class QueueStatus(StrEnum):
    WAITING = "WAITING"
    ADMITTED = "ADMITTED"


@dataclass(frozen=True)
class EventInfo:
    """Lo que el Waiting Room sabe de un evento: si exige cola y si sigue en venta (proyección de Catalog)."""

    event_id: str
    requires_queue: bool
    status: str
    version_ms: int = 0  # `occurred_at` del evento de Catalog que lo originó: un mensaje viejo no pisa a uno nuevo

    @property
    def cancelled(self) -> bool:
        return self.status == "CANCELLED"


@dataclass(frozen=True)
class PositionView:
    status: QueueStatus
    position: int | None = None
    ahead: int | None = None
    poll_after_ms: int | None = None
    admission_token: str | None = None
    expires_at_ms: int | None = None


@dataclass(frozen=True)
class Principal:
    """Identidad que sale únicamente del JWT de Identity (los `X-User-*` se ignoran)."""

    user_id: str
    role: str

    @property
    def is_client(self) -> bool:
        return self.role == "client"

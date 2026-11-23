import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


@dataclass(frozen=True)
class ComponentStatus:
    name: str
    healthy: bool
    latency_ms: float = 0.0
    error: str | None = None

@dataclass(frozen=True)
class HealthReport:
    status: str
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    components: dict[str, ComponentStatus] = field(default_factory=dict)

    @property
    def is_healthy(self) -> bool:
        return self.status == "healthy"


class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    EVENT_OWNER = "EVENT_OWNER"
    ADMIN = "ADMIN"


@dataclass(frozen=True)
class Identity:
    """Quién llama, resuelto desde el token (el `sub` del JWT es un UUID, D2) y su rol (ADR 010)."""

    user_id: str
    role: Role

    def __post_init__(self):
        uuid.UUID(str(self.user_id))  # ValueError si no es un UUID

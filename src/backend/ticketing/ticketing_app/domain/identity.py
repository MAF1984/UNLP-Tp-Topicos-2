import uuid
from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    """Roles que Identity emite en el claim `role` del JWT (ADR 010), en minúscula."""

    CLIENT = "client"
    EVENT_OWNER = "event_owner"
    ADMIN = "admin"


@dataclass(frozen=True)
class Identity:
    """Identidad del request (D2): `sub` y `role` del JWT validado por Ticketing."""

    user_id: str
    role: Role = Role.CLIENT

    def __post_init__(self):
        uuid.UUID(str(self.user_id))  # ValueError si no es un UUID (el sub del JWT, D2)

    @property
    def can_purchase(self) -> bool:
        """Solo los clientes compran (ADR 010)."""
        return self.role == Role.CLIENT

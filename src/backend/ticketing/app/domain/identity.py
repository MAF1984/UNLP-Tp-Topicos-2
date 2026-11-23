import uuid
from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    EVENT_OWNER = "EVENT_OWNER"
    ADMIN = "ADMIN"


@dataclass(frozen=True)
class Identity:
    """Identidad del request (D2): quién compra y con qué rol."""

    user_id: str
    role: Role = Role.CUSTOMER

    def __post_init__(self):
        uuid.UUID(str(self.user_id))  # ValueError si no es un UUID (el sub del JWT, D2)

    @property
    def can_purchase(self) -> bool:
        """Solo los clientes compran (ADR 010)."""
        return self.role == Role.CUSTOMER

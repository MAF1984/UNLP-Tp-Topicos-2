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

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class UuidId:
    """Identificador tipado: un HoldId nunca es igual a un OrderId aunque compartan UUID."""

    value: uuid.UUID

    @classmethod
    def new(cls):
        return cls(uuid.uuid4())

    @classmethod
    def parse(cls, raw: "str | uuid.UUID"):
        return cls(raw if isinstance(raw, uuid.UUID) else uuid.UUID(raw))

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class HoldId(UuidId):
    pass


@dataclass(frozen=True)
class OrderId(UuidId):
    pass


@dataclass(frozen=True)
class SeatId(UuidId):
    pass


@dataclass(frozen=True)
class ZoneId(UuidId):
    pass


@dataclass(frozen=True)
class UserId(UuidId):
    pass

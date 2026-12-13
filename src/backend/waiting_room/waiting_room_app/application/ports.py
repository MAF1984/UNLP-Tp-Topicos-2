from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum

from waiting_room_app.domain.models import EventInfo


class PollKind(StrEnum):
    WAITING = "WAITING"
    ADMITTED = "ADMITTED"
    ABSENT = "ABSENT"
    LIMITED = "LIMITED"


@dataclass(frozen=True)
class PollResult:
    kind: PollKind
    position: int | None = None
    queue_length: int | None = None
    expires_at_ms: int | None = None
    retry_after_ms: int | None = None


@dataclass(frozen=True)
class Admitted:
    user_id: str
    expires_at_ms: int


@dataclass(frozen=True)
class AdmissionReport:
    admitted: tuple[Admitted, ...]
    abandoned: int
    expired: int


@dataclass(frozen=True)
class Capacity:
    admit_per_second: int
    max_active: int


class CapacityPolicy(ABC):
    """Cuánto se puede admitir ahora. Hoy es fijo; un cambio posterior puede usar señales de salud (ADR 003 rev. 3)."""

    @abstractmethod
    async def capacity(self, event_id: str) -> Capacity: ...


class Clock(ABC):
    @abstractmethod
    def now_ms(self) -> int: ...


class QueueStore(ABC):
    """Estado de las colas por evento. Cada operación debe ser atómica (en Redis, un script Lua por evento)."""

    @abstractmethod
    async def join(self, event_id: str, user_id: str, now_ms: int) -> PollResult:
        """Ubica al usuario al final de la cola (idempotente) o devuelve ADMITTED si ya está activo."""

    @abstractmethod
    async def poll(self, event_id: str, user_id: str, now_ms: int, min_interval_ms: int) -> PollResult:
        """Situación del usuario y registro de presencia; LIMITED si consultó hace menos de `min_interval_ms`."""

    @abstractmethod
    async def leave(self, event_id: str, user_id: str) -> None: ...

    @abstractmethod
    async def admit(
        self,
        event_id: str,
        now_ms: int,
        *,
        limit: int,
        max_active: int,
        token_ttl_ms: int,
        presence_timeout_ms: int,
        cycle_ms: int,
    ) -> AdmissionReport:
        """Purga ausentes y vencidos y mueve a los primeros `min(limit, max_active - activos)` a activos.

        Como mucho un ciclo cada `cycle_ms` por evento, aunque lo llamen varias instancias: así N es por segundo
        del evento y no por instancia. Un llamado dentro de la ventana no hace nada."""

    @abstractmethod
    async def release(self, event_id: str, user_id: str) -> bool:
        """Libera el cupo activo del usuario (idempotente); True si tenía uno."""

    @abstractmethod
    async def get_token(self, event_id: str, user_id: str) -> str | None: ...

    @abstractmethod
    async def set_token(self, event_id: str, user_id: str, token: str, ttl_ms: int) -> str:
        """Guarda el token si no hay uno y devuelve el vigente (el primero que se guardó)."""

    @abstractmethod
    async def stats(self, event_id: str) -> tuple[int, int]:
        """(personas en la cola, compradores activos)."""


class EventDirectory(ABC):
    """Proyección local de los eventos de Catalog (si exigen cola y si siguen en venta)."""

    @abstractmethod
    async def upsert(self, info: EventInfo) -> bool:
        """Guarda el evento salvo que ya haya una versión más nueva; True si se guardó."""

    @abstractmethod
    async def get(self, event_id: str) -> EventInfo | None: ...

    @abstractmethod
    async def queue_event_ids(self) -> list[str]:
        """Eventos publicados con `requires_queue`: los que recorre el controlador de admisión."""


class TokenSigner(ABC):
    @abstractmethod
    def sign(self, user_id: str, event_id: str, expires_at_ms: int) -> str: ...

    @abstractmethod
    def jwks(self) -> dict: ...

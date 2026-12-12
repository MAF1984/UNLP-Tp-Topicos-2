from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from catalog_app.domain.entities import (
    Actor,
    Event,
    EventStatus,
    InventorySection,
    Seat,
)


class EventRepositoryPort(ABC):
    @abstractmethod
    async def create(self, event: Event) -> Event: ...

    @abstractmethod
    async def get_by_id(self, event_id: UUID, *, for_update: bool = False) -> Event | None: ...

    @abstractmethod
    async def update(self, event: Event) -> Event: ...

    @abstractmethod
    async def list_public(
        self,
        *,
        now: datetime,
        category: str | None = None,
        city: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]: ...

    @abstractmethod
    async def list_for_management(
        self,
        *,
        owner_id: UUID | None = None,
        status: EventStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Event], int]: ...


class SectionRepositoryPort(ABC):
    @abstractmethod
    async def create_with_seats(
        self,
        section: InventorySection,
        seats: list[Seat],
    ) -> InventorySection: ...

    @abstractmethod
    async def get_by_id(self, event_id: UUID, section_id: UUID) -> InventorySection | None: ...

    @abstractmethod
    async def exists_name(
        self,
        event_id: UUID,
        normalized_name: str,
        *,
        exclude_section_id: UUID | None = None,
    ) -> bool: ...

    @abstractmethod
    async def list_by_event(self, event_id: UUID) -> list[InventorySection]: ...

    @abstractmethod
    async def count_by_event(self, event_id: UUID) -> int: ...

    @abstractmethod
    async def update(self, section: InventorySection) -> InventorySection: ...

    @abstractmethod
    async def delete(self, section_id: UUID) -> None: ...

    @abstractmethod
    async def list_seats(self, section_id: UUID) -> list[Seat]: ...


class AuditLogPort(ABC):
    @abstractmethod
    async def record(
        self,
        *,
        actor_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: str,
        previous_state: dict | None,
        new_state: dict | None,
        trace_id: str | None = None,
    ) -> None: ...


class OutboxPort(ABC):
    @abstractmethod
    async def enqueue(
        self,
        *,
        event_type: str,
        aggregate_id: UUID,
        payload: dict,
        trace_id: str | None = None,
    ) -> None: ...


class TokenVerifierPort(ABC):
    @abstractmethod
    async def verify(self, token: str) -> Actor: ...


# --- relay del outbox (spec catalog-event-relay) -------------------------------------------------------------


@dataclass(frozen=True)
class PendingOutboxMessage:
    """Fila de `catalog.outbox` pendiente de publicar, tal como la reclama el relay."""

    message_id: str
    event_type: str
    aggregate_id: str
    payload: dict
    trace_id: str | None
    created_at: datetime
    attempts: int = 0


@dataclass(frozen=True)
class OutboxMessage:
    """Mensaje listo para publicar, con el envelope `{message_id, type, version, occurred_at, trace_id, ...}`."""

    message_id: str
    type: str
    version: int
    aggregate_id: str
    occurred_at: datetime
    trace_id: str
    payload: dict

    def to_envelope(self) -> dict:
        return {
            "message_id": self.message_id,
            "type": self.type,
            "version": self.version,
            "occurred_at": self.occurred_at.isoformat(),
            "trace_id": self.trace_id,
            "aggregate_id": self.aggregate_id,
            "payload": self.payload,
        }


class EventPublishError(Exception):
    """El broker no confirmó la publicación."""


class UnroutableEventError(EventPublishError):
    """El broker devolvió el mensaje: ninguna cola enlazada a la routing key (`mandatory=True`)."""


class EventPublisherPort(ABC):
    @abstractmethod
    async def publish(self, message: OutboxMessage) -> None:
        """Publica con confirmación del broker. Lanza `EventPublishError` (o `UnroutableEventError`) si falla."""


class OutboxRelayStorePort(ABC):
    @abstractmethod
    async def claim_pending(self, limit: int) -> list[PendingOutboxMessage]:
        """Filas sin publicar en orden de `seq`, bloqueadas para esta transacción (FOR UPDATE SKIP LOCKED)."""

    @abstractmethod
    async def mark_published(self, message_id: str, now: datetime) -> None: ...

    @abstractmethod
    async def record_failure(self, message_id: str, error: str) -> None:
        """Suma un intento y guarda el error; la fila sigue pendiente."""


class RelayUnitOfWorkPort(ABC):
    """Transacción de una corrida del relay: confirma al salir sin error."""

    outbox: OutboxRelayStorePort

    @abstractmethod
    async def __aenter__(self) -> "RelayUnitOfWorkPort": ...

    @abstractmethod
    async def __aexit__(self, exc_type, exc, tb) -> None: ...

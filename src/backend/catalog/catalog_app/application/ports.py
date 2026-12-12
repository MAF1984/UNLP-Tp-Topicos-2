from abc import ABC, abstractmethod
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

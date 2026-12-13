from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    ADMIN = "admin"
    EVENT_OWNER = "event_owner"
    CLIENT = "client"


class EventStatus(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    CANCELLED = "CANCELLED"


class SectionType(StrEnum):
    NUMBERED = "NUMBERED"
    GENERAL = "GENERAL"


ALLOWED_EVENT_TRANSITIONS: dict[EventStatus, frozenset[EventStatus]] = {
    EventStatus.DRAFT: frozenset({EventStatus.PUBLISHED, EventStatus.CANCELLED}),
    EventStatus.PUBLISHED: frozenset({EventStatus.CANCELLED}),
    EventStatus.CANCELLED: frozenset(),
}

DEFAULT_MAX_PER_ORDER: dict[SectionType, int] = {
    SectionType.NUMBERED: 6,
    SectionType.GENERAL: 8,
}

MAX_SEATS_PER_SECTION = 5000
MAX_PER_ORDER_CAP = 20
MAX_PARTICIPANTS_PER_EVENT = 20


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    role: Role


@dataclass(frozen=True)
class VenueData:
    name: str
    address: str
    city: str


@dataclass(frozen=True)
class ParticipantData:
    name: str
    role: str


@dataclass(frozen=True)
class RowSpec:
    row_label: str
    count: int
    start_number: int = 1
    coord_y: int | None = None


@dataclass
class Event:
    id: UUID
    owner_id: UUID
    title: str
    description: str
    category: str
    status: EventStatus
    starts_at: datetime
    ends_at: datetime
    venue: VenueData
    participants: list[ParticipantData] = field(default_factory=list)
    requires_queue: bool = False
    published_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def can_transition_to(self, target: EventStatus) -> bool:
        return target in ALLOWED_EVENT_TRANSITIONS[self.status]

    def is_visible_to(self, actor: Actor | None) -> bool:
        if self.status == EventStatus.PUBLISHED:
            return True
        if actor is None:
            return False
        return actor.role == Role.ADMIN or actor.user_id == self.owner_id


@dataclass
class InventorySection:
    id: UUID
    event_id: UUID
    name: str
    section_type: SectionType
    price_cents: int
    currency: str
    capacity: int
    max_per_order: int
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Seat:
    id: UUID
    section_id: UUID
    row_label: str
    seat_number: int
    coord_x: int
    coord_y: int

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from catalog_app.application.search import SearchHit
from catalog_app.domain.entities import (
    Event,
    EventStatus,
    InventorySection,
    ParticipantData,
    RowSpec,
    Seat,
    SectionType,
    VenueData,
)


class VenueSchema(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    address: str = Field(min_length=1, max_length=300)
    city: str = Field(min_length=1, max_length=120)

    def to_domain(self) -> VenueData:
        return VenueData(name=self.name, address=self.address, city=self.city)


class ParticipantSchema(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=64)

    def to_domain(self) -> ParticipantData:
        return ParticipantData(name=self.name, role=self.role)


class RowSpecInput(BaseModel):
    row_label: str = Field(min_length=1, max_length=16)
    count: int = Field(ge=1)
    start_number: int = Field(default=1, ge=1)
    coord_y: int | None = None

    def to_domain(self) -> RowSpec:
        return RowSpec(
            row_label=self.row_label,
            count=self.count,
            start_number=self.start_number,
            coord_y=self.coord_y,
        )


class CreateEventRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    category: str = Field(min_length=1, max_length=64)
    starts_at: datetime
    ends_at: datetime
    venue: VenueSchema
    participants: list[ParticipantSchema] = Field(default_factory=list, max_length=20)
    requires_queue: bool = False


class UpdateEventRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    venue: VenueSchema | None = None
    participants: list[ParticipantSchema] | None = Field(default=None, max_length=20)
    requires_queue: bool | None = None


class SectionResponse(BaseModel):
    id: UUID
    event_id: UUID
    name: str
    section_type: SectionType
    price_cents: int
    currency: str
    capacity: int
    max_per_order: int

    @classmethod
    def from_domain(cls, sec: InventorySection) -> "SectionResponse":
        return cls(
            id=sec.id,
            event_id=sec.event_id,
            name=sec.name,
            section_type=sec.section_type,
            price_cents=sec.price_cents,
            currency=sec.currency,
            capacity=sec.capacity,
            max_per_order=sec.max_per_order,
        )


class EventResponse(BaseModel):
    id: UUID
    owner_id: UUID
    title: str
    description: str
    category: str
    status: EventStatus
    starts_at: datetime
    ends_at: datetime
    venue: VenueSchema
    participants: list[ParticipantSchema]
    requires_queue: bool = False
    published_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_domain(cls, event: Event) -> "EventResponse":
        return cls(
            id=event.id,
            owner_id=event.owner_id,
            title=event.title,
            description=event.description,
            category=event.category,
            status=event.status,
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            venue=VenueSchema(
                name=event.venue.name,
                address=event.venue.address,
                city=event.venue.city,
            ),
            participants=[
                ParticipantSchema(name=p.name, role=p.role) for p in event.participants
            ],
            requires_queue=event.requires_queue,
            published_at=event.published_at,
            cancelled_at=event.cancelled_at,
            created_at=event.created_at,
            updated_at=event.updated_at,
        )


class EventDetailResponse(EventResponse):
    sections: list[SectionResponse] = Field(default_factory=list)

    @classmethod
    def from_domain_with_sections(
        cls,
        event: Event,
        sections: list[InventorySection],
    ) -> "EventDetailResponse":
        base = EventResponse.from_domain(event)
        return cls(
            **base.model_dump(),
            sections=[SectionResponse.from_domain(s) for s in sections],
        )


class EventListResponse(BaseModel):
    items: list[EventResponse]
    total: int
    page: int
    page_size: int


class SearchItemResponse(EventResponse):
    price_from_cents: int | None = None
    score: float | None = None

    @classmethod
    def from_hit(cls, hit: SearchHit) -> "SearchItemResponse":
        return cls(
            **EventResponse.from_domain(hit.event).model_dump(),
            price_from_cents=hit.price_from_cents,
            score=hit.score,
        )


class SearchResponse(BaseModel):
    items: list[SearchItemResponse]
    total: int
    page: int
    page_size: int


class CreateSectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    section_type: SectionType
    price_cents: int = Field(ge=0)
    currency: str = Field(default="ARS", min_length=3, max_length=3)
    capacity: int | None = None
    max_per_order: int | None = None
    rows: list[RowSpecInput] | None = None


class UpdateSectionRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    price_cents: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    capacity: int | None = None
    max_per_order: int | None = None


class SeatResponse(BaseModel):
    id: UUID
    section_id: UUID
    row_label: str
    seat_number: int
    coord_x: int
    coord_y: int

    @classmethod
    def from_domain(cls, seat: Seat) -> "SeatResponse":
        return cls(
            id=seat.id,
            section_id=seat.section_id,
            row_label=seat.row_label,
            seat_number=seat.seat_number,
            coord_x=seat.coord_x,
            coord_y=seat.coord_y,
        )

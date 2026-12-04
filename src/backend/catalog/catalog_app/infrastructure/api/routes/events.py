from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.domain.entities import Actor, EventStatus
from catalog_app.infrastructure.api.dependencies import (
    get_event_service,
    get_inventory_service,
    get_optional_actor,
    require_manager_actor,
)
from catalog_app.infrastructure.api.schemas import (
    CreateEventRequest,
    CreateSectionRequest,
    EventDetailResponse,
    EventListResponse,
    EventResponse,
    SeatResponse,
    SectionResponse,
    UpdateEventRequest,
    UpdateSectionRequest,
)

router = APIRouter(prefix="/events", tags=["Events"])


def _trace_id(request: Request) -> str | None:
    return request.headers.get("traceparent") or request.headers.get("X-Request-ID")


@router.get("", response_model=EventListResponse)
async def list_public_events(
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    svc: EventService = Depends(get_event_service),
) -> EventListResponse:
    items, total = await svc.list_public_events(
        category=category,
        city=city,
        page=page,
        page_size=page_size,
    )
    return EventListResponse(
        items=[EventResponse.from_domain(e) for e in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
async def create_event(
    body: CreateEventRequest,
    actor: Actor = Depends(require_manager_actor),
    svc: EventService = Depends(get_event_service),
) -> EventResponse:
    event = await svc.create_event(
        actor=actor,
        title=body.title,
        description=body.description,
        category=body.category,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        venue=body.venue.to_domain(),
        participants=[p.to_domain() for p in body.participants],
    )
    return EventResponse.from_domain(event)


# Declarado ANTES de /{event_id} para evitar colisión con "mine"
@router.get("/mine", response_model=EventListResponse)
async def list_my_events(
    event_status: EventStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    actor: Actor = Depends(require_manager_actor),
    svc: EventService = Depends(get_event_service),
) -> EventListResponse:
    items, total = await svc.list_management_events(
        actor=actor,
        status=event_status,
        page=page,
        page_size=page_size,
    )
    return EventListResponse(
        items=[EventResponse.from_domain(e) for e in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{event_id}", response_model=EventDetailResponse)
async def get_event_detail(
    event_id: UUID,
    actor: Actor | None = Depends(get_optional_actor),
    event_svc: EventService = Depends(get_event_service),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> EventDetailResponse:
    event = await event_svc.get_event(event_id=event_id, actor=actor)
    sections = await inv_svc.list_sections(event_id=event_id, actor=actor)
    return EventDetailResponse.from_domain_with_sections(event, sections)


@router.patch("/{event_id}", response_model=EventResponse)
async def update_event(
    event_id: UUID,
    body: UpdateEventRequest,
    request: Request,
    actor: Actor = Depends(require_manager_actor),
    svc: EventService = Depends(get_event_service),
) -> EventResponse:
    updated = await svc.update_event(
        actor=actor,
        event_id=event_id,
        title=body.title,
        description=body.description,
        category=body.category,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        venue=body.venue.to_domain() if body.venue is not None else None,
        participants=[p.to_domain() for p in body.participants]
        if body.participants is not None
        else None,
        trace_id=_trace_id(request),
    )
    return EventResponse.from_domain(updated)


@router.post("/{event_id}/publish", response_model=EventResponse)
async def publish_event(
    event_id: UUID,
    request: Request,
    actor: Actor = Depends(require_manager_actor),
    svc: EventService = Depends(get_event_service),
) -> EventResponse:
    published = await svc.publish_event(
        actor=actor,
        event_id=event_id,
        trace_id=_trace_id(request),
    )
    return EventResponse.from_domain(published)


@router.post("/{event_id}/cancel", response_model=EventResponse)
async def cancel_event(
    event_id: UUID,
    request: Request,
    actor: Actor = Depends(require_manager_actor),
    svc: EventService = Depends(get_event_service),
) -> EventResponse:
    cancelled = await svc.cancel_event(
        actor=actor,
        event_id=event_id,
        trace_id=_trace_id(request),
    )
    return EventResponse.from_domain(cancelled)


@router.get("/{event_id}/sections", response_model=list[SectionResponse])
async def list_event_sections(
    event_id: UUID,
    actor: Actor | None = Depends(get_optional_actor),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> list[SectionResponse]:
    sections = await inv_svc.list_sections(event_id=event_id, actor=actor)
    return [SectionResponse.from_domain(s) for s in sections]


@router.post(
    "/{event_id}/sections",
    response_model=SectionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_event_section(
    event_id: UUID,
    body: CreateSectionRequest,
    actor: Actor = Depends(require_manager_actor),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> SectionResponse:
    section = await inv_svc.add_section(
        actor=actor,
        event_id=event_id,
        name=body.name,
        section_type=body.section_type,
        price_cents=body.price_cents,
        currency=body.currency,
        capacity=body.capacity,
        max_per_order=body.max_per_order,
        rows=[r.to_domain() for r in body.rows] if body.rows is not None else None,
    )
    return SectionResponse.from_domain(section)


@router.patch("/{event_id}/sections/{section_id}", response_model=SectionResponse)
async def update_event_section(
    event_id: UUID,
    section_id: UUID,
    body: UpdateSectionRequest,
    request: Request,
    actor: Actor = Depends(require_manager_actor),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> SectionResponse:
    updated = await inv_svc.update_section(
        actor=actor,
        event_id=event_id,
        section_id=section_id,
        name=body.name,
        price_cents=body.price_cents,
        currency=body.currency,
        capacity=body.capacity,
        max_per_order=body.max_per_order,
        trace_id=_trace_id(request),
    )
    return SectionResponse.from_domain(updated)


@router.delete(
    "/{event_id}/sections/{section_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_event_section(
    event_id: UUID,
    section_id: UUID,
    actor: Actor = Depends(require_manager_actor),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> Response:
    await inv_svc.delete_section(
        actor=actor,
        event_id=event_id,
        section_id=section_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{event_id}/sections/{section_id}/seats", response_model=list[SeatResponse])
async def list_section_seats(
    event_id: UUID,
    section_id: UUID,
    actor: Actor | None = Depends(get_optional_actor),
    inv_svc: InventoryService = Depends(get_inventory_service),
) -> list[SeatResponse]:
    seats = await inv_svc.list_seats(event_id=event_id, section_id=section_id, actor=actor)
    return [SeatResponse.from_domain(s) for s in seats]

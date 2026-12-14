from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from catalog_app.application import cache_keys
from catalog_app.application.cache_ports import CacheOutcome, CacheUnavailable, Loaded, ReadResult
from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.application.read_through import ReadThrough
from catalog_app.application.search import MAX_PAGE_SIZE, MAX_QUERY_LENGTH, build_criteria
from catalog_app.domain.entities import Actor, EventStatus
from catalog_app.domain.exceptions import EventNotFoundError
from catalog_app.infrastructure.api.cache_headers import apply_x_cache
from catalog_app.infrastructure.api.dependencies import (
    ReadServices,
    get_cache_settings,
    get_event_service,
    get_inventory_service,
    get_optional_actor,
    get_read_services,
    get_read_through,
    require_manager_actor,
)
from catalog_app.infrastructure.api.schemas import (
    CreateEventRequest,
    CreateSectionRequest,
    EventDetailResponse,
    EventListResponse,
    EventResponse,
    SearchItemResponse,
    SearchResponse,
    SeatResponse,
    SectionResponse,
    UpdateEventRequest,
    UpdateSectionRequest,
)
from catalog_app.infrastructure.cache.config import CacheSettings

router = APIRouter(prefix="/events", tags=["Events"])


def _trace_id(request: Request) -> str | None:
    return request.headers.get("traceparent") or request.headers.get("X-Request-ID")


def _cached_json(result: ReadResult) -> Response:
    """Cuerpo ya serializado (el de la caché o el recién cargado) con su cabecera de diagnóstico."""
    response = Response(content=result.value, media_type="application/json")
    apply_x_cache(response, result.outcome)
    return response


async def _counter_or_none(read_through: ReadThrough, key: str) -> int | None:
    """Versión vigente de un namespace; `None` si la caché no responde (la lectura sale directo de PostgreSQL)."""
    if not read_through.cache.enabled:
        return 0
    try:
        return await read_through.cache.counter(key)
    except CacheUnavailable:
        return None


@router.get("", response_model=EventListResponse)
async def list_public_events(
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    read_through: ReadThrough = Depends(get_read_through),
    settings: CacheSettings = Depends(get_cache_settings),
    reader: ReadServices = Depends(get_read_services),
) -> Response:
    async def load() -> Loaded:
        async with reader.open() as (svc, _):
            items, total = await svc.list_public_events(
                category=category, city=city, page=page, page_size=page_size
            )
        body = EventListResponse(
            items=[EventResponse.from_domain(e) for e in items], total=total, page=page, page_size=page_size
        )
        return Loaded(body.model_dump_json())

    namespace = await _counter_or_none(read_through, cache_keys.LIST_NAMESPACE_KEY)
    if namespace is None:
        return _cached_json(await read_through.bypass(load, name="event_list"))
    key = cache_keys.event_list_key(namespace, category, city, page, page_size)
    result = await read_through.get(key, load, ttl_s=settings.list_ttl_s, grace_s=settings.grace_s, name="event_list")
    return _cached_json(result)


@router.get("/search", response_model=SearchResponse)
async def search_events(
    q: str | None = Query(default=None, max_length=MAX_QUERY_LENGTH),
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    starts_from: datetime | None = Query(default=None, alias="from"),
    starts_to: datetime | None = Query(default=None, alias="to"),
    min_price_cents: int | None = Query(default=None, ge=0),
    max_price_cents: int | None = Query(default=None, ge=0),
    organizer: UUID | None = Query(default=None),
    participant: str | None = Query(default=None),
    sort: Literal["relevance", "date"] | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    read_through: ReadThrough = Depends(get_read_through),
    settings: CacheSettings = Depends(get_cache_settings),
    reader: ReadServices = Depends(get_read_services),
) -> Response:
    # Declarada antes de `/{event_id}`: "search" no es un UUID de evento.
    # Los parámetros se validan y normalizan antes de tocar la caché: un 422 nunca se guarda.
    criteria = build_criteria(
        q=q, category=category, city=city, starts_from=starts_from, starts_to=starts_to,
        min_price_cents=min_price_cents, max_price_cents=max_price_cents, organizer=organizer,
        participant=participant, sort=sort, page=page, page_size=page_size,
    )

    async def load() -> Loaded:
        async with reader.open_search() as svc:
            result = await svc.execute(criteria)
        body = SearchResponse(
            items=[SearchItemResponse.from_hit(hit) for hit in result.items],
            total=result.total, page=page, page_size=page_size,
        )
        return Loaded(body.model_dump_json())

    namespace = await _counter_or_none(read_through, cache_keys.LIST_NAMESPACE_KEY)
    if namespace is None:
        return _cached_json(await read_through.bypass(load, name="event_search"))
    result = await read_through.get(
        cache_keys.event_search_key(namespace, criteria), load,
        ttl_s=settings.search_ttl_s, grace_s=settings.grace_s, name="event_search",
    )
    return _cached_json(result)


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
        requires_queue=body.requires_queue,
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
    read_through: ReadThrough = Depends(get_read_through),
    settings: CacheSettings = Depends(get_cache_settings),
    reader: ReadServices = Depends(get_read_services),
) -> Response:
    async def load_public() -> Loaded:
        # La carga compartida es siempre anónima: solo un evento PUBLISHED, idéntico para cualquier solicitante.
        async with reader.open() as (svc, inventory):
            event = await svc.get_event(event_id=event_id, actor=None)
            sections = await inventory.list_sections(event_id=event_id, actor=None)
        return Loaded(EventDetailResponse.from_domain_with_sections(event, sections).model_dump_json())

    try:
        result = await read_through.get(
            cache_keys.event_detail_key(event_id),
            load_public,
            ttl_s=settings.detail_ttl_s,
            grace_s=settings.grace_s,
            guard_key=cache_keys.event_generation_key(event_id),
            name="event_detail",
        )
    except EventNotFoundError:
        if actor is None:
            raise
        # Borrador o cancelado visto por su owner o un admin: depende de la identidad, no pasa por la caché.
        event = await event_svc.get_event(event_id=event_id, actor=actor)
        sections = await inv_svc.list_sections(event_id=event_id, actor=actor)
        body = EventDetailResponse.from_domain_with_sections(event, sections).model_dump_json()
        result = ReadResult(body, CacheOutcome.BYPASS)
    return _cached_json(result)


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
        requires_queue=body.requires_queue,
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
    read_through: ReadThrough = Depends(get_read_through),
    settings: CacheSettings = Depends(get_cache_settings),
    reader: ReadServices = Depends(get_read_services),
) -> Response:
    def serialize(seats) -> str:
        return "[" + ",".join(SeatResponse.from_domain(s).model_dump_json() for s in seats) + "]"

    async def load_public() -> Loaded:
        async with reader.open() as (_, inventory):
            seats = await inventory.list_seats(event_id=event_id, section_id=section_id, actor=None)
        return Loaded(serialize(seats))

    seats_generation = await _counter_or_none(read_through, cache_keys.seats_generation_key(event_id))
    try:
        if seats_generation is None:
            result = await read_through.bypass(load_public, name="seat_grid")
        else:
            result = await read_through.get(
                cache_keys.seat_grid_key(event_id, seats_generation, section_id),
                load_public,
                ttl_s=settings.seats_ttl_s,
                grace_s=settings.grace_s,
                guard_key=cache_keys.seats_generation_key(event_id),
                name="seat_grid",
            )
    except EventNotFoundError:
        if actor is None:
            raise
        seats = await inv_svc.list_seats(event_id=event_id, section_id=section_id, actor=actor)
        result = ReadResult(serialize(seats), CacheOutcome.BYPASS)
    return _cached_json(result)

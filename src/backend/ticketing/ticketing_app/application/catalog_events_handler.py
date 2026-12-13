import logging

from ticketing_app.application.availability_cache import AvailabilityCacheInvalidator
from ticketing_app.application.catalog_contract import (
    CANCELLED,
    CAPACITY_CHANGED,
    PUBLISHED,
    CancelledEvent,
    CapacityChangedEvent,
    InvalidCatalogEvent,
    PublishedEvent,
    UpdatedEvent,
    parse_catalog_event,
)
from ticketing_app.application.ports import CapacityChangeStatus, EventSaleStatus, QueueFlagStatus, UnitOfWork
from ticketing_app.domain.errors import EventNotProjected, SectionNotProjected

logger = logging.getLogger("ticketing.catalog_events")
CONSUMER = "ticketing.catalog-events"


class CatalogEventsHandler:
    """Consumidor de los eventos de Catalog (design D6): proyecta el inventario al publicar, detiene la venta al
    cancelar y ajusta la capacidad de las zonas. Se ejecuta dentro de `process_event` (inbox y efecto en una
    transacción); un evento más viejo que el ya aplicado se ignora sin error (D7). Con un invalidador configurado, al
    confirmarse la proyección borra la disponibilidad cacheada del evento (design D7 de 07-cache-multicapa)."""

    def __init__(self, availability_invalidator: AvailabilityCacheInvalidator | None = None):
        self._invalidator = availability_invalidator

    def _invalidate_after_commit(self, uow: UnitOfWork, event_id, event_type: str) -> None:
        if self._invalidator is not None:
            uow.after_commit(lambda: self._invalidator.invalidate(event_id, event_type))

    async def handle(self, uow: UnitOfWork, envelope: dict) -> None:
        event = parse_catalog_event(envelope)  # InvalidCatalogEvent -> reintento con backoff y DLQ
        if isinstance(event, PublishedEvent):
            await self._on_published(uow, event)
        elif isinstance(event, CancelledEvent):
            await self._on_cancelled(uow, event)
        elif isinstance(event, CapacityChangedEvent):
            await self._on_capacity_changed(uow, event)
        elif isinstance(event, UpdatedEvent):
            await self._on_updated(uow, event)  # de los metadatos descriptivos solo se replica `requires_queue`
        else:  # pragma: no cover - parse_catalog_event solo devuelve los tipos anteriores
            raise InvalidCatalogEvent(f"Evento sin handler: {type(event).__name__}")

    async def _on_published(self, uow: UnitOfWork, event: PublishedEvent) -> None:
        if not await uow.catalog.upsert_event_sale(event.event_id, EventSaleStatus.ON_SALE, event.occurred_at):
            logger.info("published obsoleto o repetido ignorado: evento %s (%s)", event.event_id, event.occurred_at)
            return
        await uow.catalog.project_sections(event.event_id, event.sections)
        await uow.catalog.set_requires_queue(event.event_id, event.requires_queue, event.occurred_at)
        self._invalidate_after_commit(uow, event.event_id, PUBLISHED)

    async def _on_updated(self, uow: UnitOfWork, event: UpdatedEvent) -> None:
        status = await uow.catalog.set_requires_queue(event.event_id, event.requires_queue, event.occurred_at)
        if status == QueueFlagStatus.NOT_PROJECTED:  # llegó antes que la publicación: se reintenta con backoff
            raise EventNotProjected(f"Evento {event.event_id} sin proyectar")
        if status == QueueFlagStatus.STALE:
            logger.info("updated obsoleto ignorado: evento %s (%s)", event.event_id, event.occurred_at)

    async def _on_cancelled(self, uow: UnitOfWork, event: CancelledEvent) -> None:
        if not await uow.catalog.upsert_event_sale(event.event_id, EventSaleStatus.CANCELLED, event.occurred_at):
            logger.info("cancelled obsoleto o repetido ignorado: evento %s", event.event_id)
            return
        self._invalidate_after_commit(uow, event.event_id, CANCELLED)

    async def _on_capacity_changed(self, uow: UnitOfWork, event: CapacityChangedEvent) -> None:
        change = await uow.catalog.change_zone_capacity(event.section_id, event.new_capacity, event.occurred_at)
        if change.status == CapacityChangeStatus.NOT_PROJECTED:
            raise SectionNotProjected(f"Sección {event.section_id} del evento {event.event_id} sin proyectar")
        if change.status == CapacityChangeStatus.STALE:
            logger.info("capacity_changed obsoleto ignorado: sección %s", event.section_id)
            return
        self._invalidate_after_commit(uow, event.event_id, CAPACITY_CHANGED)
        if change.capacity > event.new_capacity:  # D8: lo retenido y vendido supera la capacidad pedida
            logger.warning(
                "Reducción de capacidad por debajo de lo retenido y vendido: evento %s, sección %s, new_capacity %s, "
                "held + sold %s (la capacidad queda en %s)",
                event.event_id, event.section_id, event.new_capacity, change.capacity, change.capacity,
            )

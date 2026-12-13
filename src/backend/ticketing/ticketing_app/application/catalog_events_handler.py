import logging
import uuid
from datetime import UTC, datetime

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
from ticketing_app.application.ports import (
    CapacityChangeStatus,
    Clock,
    EventSaleStatus,
    QueueFlagStatus,
    UnitOfWork,
)
from ticketing_app.domain.errors import EventNotProjected, SectionNotProjected
from ticketing_app.domain.refund import Refund, RefundAuditAction, RefundAuditEntry, RefundKind, RefundStatus
from ticketing_app.domain.ticket import TicketStatus

logger = logging.getLogger("ticketing.catalog_events")
CONSUMER = "ticketing.catalog-events"
DEFAULT_CANCEL_BATCH_SIZE = 100


class CatalogEventsHandler:
    """Consumidor de los eventos de Catalog (design D6 y ADR 008 rev. 2): proyecta el inventario al publicar,
    actualiza `requires_queue` y `starts_at` en `updated`, detiene la venta y dispara devoluciones automáticas en lote
    al cancelar, y ajusta la capacidad de las zonas."""

    def __init__(
        self,
        availability_invalidator: AvailabilityCacheInvalidator | None = None,
        *,
        clock: Clock | None = None,
        cancel_batch_size: int = DEFAULT_CANCEL_BATCH_SIZE,
    ):
        self._invalidator = availability_invalidator
        self._clock = clock
        self._cancel_batch_size = max(1, int(cancel_batch_size))

    def _now(self) -> datetime:
        return self._clock.now() if self._clock is not None else datetime.now(UTC)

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
            await self._on_updated(uow, event)
        else:  # pragma: no cover - parse_catalog_event solo devuelve los tipos anteriores
            raise InvalidCatalogEvent(f"Evento sin handler: {type(event).__name__}")

    async def _on_published(self, uow: UnitOfWork, event: PublishedEvent) -> None:
        if not await uow.catalog.upsert_event_sale(
            event.event_id, EventSaleStatus.ON_SALE, event.occurred_at, starts_at=event.starts_at
        ):
            logger.info("published obsoleto o repetido ignorado: evento %s (%s)", event.event_id, event.occurred_at)
            return
        await uow.catalog.project_sections(event.event_id, event.sections)
        await uow.catalog.set_requires_queue(
            event.event_id, event.requires_queue, event.occurred_at, starts_at=event.starts_at
        )
        self._invalidate_after_commit(uow, event.event_id, PUBLISHED)

    async def _on_updated(self, uow: UnitOfWork, event: UpdatedEvent) -> None:
        status = await uow.catalog.set_requires_queue(
            event.event_id, event.requires_queue, event.occurred_at, starts_at=event.starts_at
        )
        if status == QueueFlagStatus.NOT_PROJECTED:
            raise EventNotProjected(f"Evento {event.event_id} sin proyectar")
        if status == QueueFlagStatus.STALE:
            logger.info("updated obsoleto ignorado: evento %s (%s)", event.event_id, event.occurred_at)

    async def _on_cancelled(self, uow: UnitOfWork, event: CancelledEvent) -> None:
        if not await uow.catalog.upsert_event_sale(event.event_id, EventSaleStatus.CANCELLED, event.occurred_at):
            logger.info("cancelled obsoleto o repetido ignorado: evento %s", event.event_id)
            return
        self._invalidate_after_commit(uow, event.event_id, CANCELLED)
        await self._trigger_cancellation_refunds(uow, event.event_id)

    async def _trigger_cancellation_refunds(self, uow: UnitOfWork, event_id: uuid.UUID) -> int:
        """Recorre órdenes PAID del evento en lotes acotados por cursor y encola reembolsos automáticos idempotentes."""
        now = self._now()
        cursor: uuid.UUID | None = None
        enqueued = 0
        while True:
            orders = await uow.orders.list_paid_by_event_batch(
                event_id, after_order_id=cursor, limit=self._cancel_batch_size
            )
            if not orders:
                break
            for order in orders:
                if not order.payment_id:
                    continue
                active = await uow.refunds.get_active_by_order(order.order_id)
                if active is not None:
                    if active.status == RefundStatus.REQUESTED:
                        promoted = active.promote_on_event_cancelled(now, note="EVENT_CANCELLED")
                        await uow.refunds.save(promoted, expected_version=active.version)
                        await uow.tickets.set_status_by_order(order.order_id, TicketStatus.REFUND_IN_PROGRESS)
                        await uow.refunds.add_audit(
                            RefundAuditEntry.create(
                                refund_id=promoted.refund_id,
                                order_id=order.order_id,
                                actor_id=None,
                                actor_role="system",
                                action=RefundAuditAction.AUTO_CANCELLED,
                                now=now,
                                note="EVENT_CANCELLED",
                            )
                        )
                        await uow.outbox.add(
                            "payments.refund.requested.v1",
                            str(order.order_id),
                            {
                                "payment_id": promoted.payment_id,
                                "refund_id": str(promoted.refund_id),
                                "order_id": str(order.order_id),
                            },
                        )
                        enqueued += 1
                    continue

                refund = Refund.request_automatic(
                    order_id=order.order_id,
                    payment_id=order.payment_id,
                    reason="EVENT_CANCELLED",
                    kind=RefundKind.EVENT_CANCELLED,
                    now=now,
                    user_id=order.user_id,
                    event_id=event_id,
                )
                if not await uow.refunds.add(refund):
                    continue
                await uow.tickets.set_status_by_order(order.order_id, TicketStatus.REFUND_IN_PROGRESS)
                await uow.refunds.add_audit(
                    RefundAuditEntry.create(
                        refund_id=refund.refund_id,
                        order_id=order.order_id,
                        actor_id=None,
                        actor_role="system",
                        action=RefundAuditAction.AUTO_CANCELLED,
                        now=now,
                        note="EVENT_CANCELLED",
                    )
                )
                await uow.outbox.add(
                    "payments.refund.requested.v1",
                    str(order.order_id),
                    {
                        "payment_id": refund.payment_id,
                        "refund_id": str(refund.refund_id),
                        "order_id": str(order.order_id),
                    },
                )
                enqueued += 1
            cursor = orders[-1].order_id.value
            if len(orders) < self._cancel_batch_size:
                break
        if enqueued:
            logger.info("Cancelación de evento %s: %d devoluciones automáticas encoladas", event_id, enqueued)
        return enqueued

    async def _on_capacity_changed(self, uow: UnitOfWork, event: CapacityChangedEvent) -> None:
        change = await uow.catalog.change_zone_capacity(event.section_id, event.new_capacity, event.occurred_at)
        if change.status == CapacityChangeStatus.NOT_PROJECTED:
            raise SectionNotProjected(f"Sección {event.section_id} del evento {event.event_id} sin proyectar")
        if change.status == CapacityChangeStatus.STALE:
            logger.info("capacity_changed obsoleto ignorado: sección %s", event.section_id)
            return
        self._invalidate_after_commit(uow, event.event_id, CAPACITY_CHANGED)
        if change.capacity > event.new_capacity:
            logger.warning(
                "Reducción de capacidad por debajo de lo retenido y vendido: evento %s, sección %s, new_capacity %s, "
                "held + sold %s (la capacidad queda en %s)",
                event.event_id,
                event.section_id,
                event.new_capacity,
                change.capacity,
                change.capacity,
            )

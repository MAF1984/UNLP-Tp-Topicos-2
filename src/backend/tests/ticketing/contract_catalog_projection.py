"""Contrato del puerto CatalogProjection: lo cumplen el fake en memoria y el adaptador PostgreSQL (design D6-D9)."""

import uuid
from datetime import UTC, datetime, timedelta

from ticketing_app.application.ports import (
    CapacityChangeStatus,
    EventSaleStatus,
    ProjectedSeat,
    ProjectedSection,
    QueueFlagStatus,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=1)
T2 = T0 + timedelta(minutes=2)


def numbered(section_id=None, seats=3, price=150000) -> ProjectedSection:
    section_id = section_id or uuid.uuid4()
    return ProjectedSection(
        section_id=section_id, type="NUMBERED", price_minor=price, currency="ARS",
        seats=tuple(ProjectedSeat(uuid.uuid4(), "A", n) for n in range(1, seats + 1)),
    )


def general(section_id=None, capacity=500, price=80000) -> ProjectedSection:
    return ProjectedSection(
        section_id=section_id or uuid.uuid4(), type="GENERAL", price_minor=price, currency="ARS", capacity=capacity,
    )


async def check_event_sale_ordering(uow_factory) -> None:
    """upsert_event_sale solo avanza con un occurred_at más nuevo y devuelve si aplicó el cambio."""
    event_id = uuid.uuid4()
    async with uow_factory() as uow:
        assert await uow.catalog.get_event_sale(event_id) is None
        assert await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.ON_SALE, T1) is True
        sale = await uow.catalog.get_event_sale(event_id)
        assert (sale.status, sale.last_event_at) == (EventSaleStatus.ON_SALE, T1)

        assert await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.CANCELLED, T0) is False  # más viejo
        assert await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.CANCELLED, T1) is False  # igual
        assert (await uow.catalog.get_event_sale(event_id)).status == EventSaleStatus.ON_SALE

        assert await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.CANCELLED, T2) is True
        sale = await uow.catalog.get_event_sale(event_id)
        assert (sale.status, sale.last_event_at) == (EventSaleStatus.CANCELLED, T2)


async def check_project_sections_is_idempotent(uow_factory) -> None:
    event_id = uuid.uuid4()
    zone = general()
    async with uow_factory() as uow:
        await uow.catalog.project_sections(event_id, [numbered(), zone])
        await uow.catalog.project_sections(event_id, [numbered(), zone])  # reproyectar no falla ni duplica la zona
        result = await uow.catalog.change_zone_capacity(zone.section_id, 500, T1)
    assert result.status == CapacityChangeStatus.APPLIED and result.capacity == 500 and result.available == 500


async def check_capacity_change(uow_factory) -> None:
    event_id = uuid.uuid4()
    zone = general(capacity=500)
    async with uow_factory() as uow:
        missing = await uow.catalog.change_zone_capacity(uuid.uuid4(), 100, T1)
        assert missing.status == CapacityChangeStatus.NOT_PROJECTED

        await uow.catalog.project_sections(event_id, [zone])
        grown = await uow.catalog.change_zone_capacity(zone.section_id, 650, T1)
        assert (grown.status, grown.capacity, grown.available) == (CapacityChangeStatus.APPLIED, 650, 650)

        stale = await uow.catalog.change_zone_capacity(zone.section_id, 100, T0)
        assert stale.status == CapacityChangeStatus.STALE
        same = await uow.catalog.change_zone_capacity(zone.section_id, 100, T1)
        assert same.status == CapacityChangeStatus.STALE  # mismo occurred_at: ya aplicado

        shrunk = await uow.catalog.change_zone_capacity(zone.section_id, 600, T2)
        assert (shrunk.status, shrunk.capacity, shrunk.available) == (CapacityChangeStatus.APPLIED, 600, 600)


async def check_requires_queue_projection(uow_factory) -> None:
    """`requires_queue` se proyecta junto al estado de venta, con su propia línea de tiempo y sin pisar la de estado."""
    event_id = uuid.uuid4()
    async with uow_factory() as uow:
        assert await uow.catalog.set_requires_queue(event_id, True, T1) == QueueFlagStatus.NOT_PROJECTED
        assert await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.ON_SALE, T1) is True
        assert (await uow.catalog.get_event_sale(event_id)).requires_queue is False  # por defecto, sin cola

        assert await uow.catalog.set_requires_queue(event_id, True, T1) == QueueFlagStatus.APPLIED
        assert (await uow.catalog.get_event_sale(event_id)).requires_queue is True
        assert await uow.catalog.set_requires_queue(event_id, False, T1) == QueueFlagStatus.STALE  # igual
        assert await uow.catalog.set_requires_queue(event_id, False, T0) == QueueFlagStatus.STALE  # más viejo
        assert (await uow.catalog.get_event_sale(event_id)).requires_queue is True

        assert await uow.catalog.set_requires_queue(event_id, False, T2) == QueueFlagStatus.APPLIED
        assert (await uow.catalog.get_event_sale(event_id)).requires_queue is False

        # cancelar no toca el flag ni su línea de tiempo
        await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.CANCELLED, T2 + timedelta(minutes=1))
        sale = await uow.catalog.get_event_sale(event_id)
        assert (sale.status, sale.requires_queue) == (EventSaleStatus.CANCELLED, False)

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from catalog.fakes import (
    InMemoryAuditLog,
    InMemoryEventRepository,
    InMemoryOutbox,
    InMemorySectionRepository,
)
from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.domain.entities import (
    Actor,
    Role,
    RowSpec,
    SectionType,
    VenueData,
)
from catalog_app.domain.exceptions import (
    DuplicateSeatError,
    EventCancelledError,
    LayoutImmutableError,
    SeatLimitExceededError,
    SectionAlreadyExistsError,
    SectionNotNumberedError,
    ValidationError,
)


async def _setup_draft_event():
    event_repo = InMemoryEventRepository()
    section_repo = InMemorySectionRepository()
    audit_log = InMemoryAuditLog()
    outbox = InMemoryOutbox()
    event_svc = EventService(
        event_repo=event_repo,
        section_repo=section_repo,
        audit_log=audit_log,
        outbox=outbox,
    )
    inv_svc = InventoryService(
        event_repo=event_repo,
        section_repo=section_repo,
        audit_log=audit_log,
        outbox=outbox,
    )
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts = datetime.now(UTC) + timedelta(days=5)
    event = await event_svc.create_event(
        actor=owner,
        title="Concierto Mixto",
        description="Platea y campo",
        category="music",
        starts_at=starts,
        ends_at=starts + timedelta(hours=2),
        venue=VenueData(name="Teatro Argentino", address="51 y 9", city="La Plata"),
    )
    return event_svc, inv_svc, owner, event, audit_log, outbox


@pytest.mark.asyncio
async def test_add_mixed_sections_defaults_and_seat_generation():
    _, inv_svc, owner, event, _, _ = await _setup_draft_event()

    numbered = await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Platea Baja",
        section_type=SectionType.NUMBERED,
        price_cents=25000,
        rows=[RowSpec(row_label="A", count=4), RowSpec(row_label="B", count=4)],
    )
    assert numbered.capacity == 8
    assert numbered.max_per_order == 6
    assert numbered.currency == "ARS"

    seats = await inv_svc.list_seats(event_id=event.id, section_id=numbered.id, actor=owner)
    assert len(seats) == 8
    assert (seats[0].row_label, seats[0].seat_number) == ("A", 1)

    general = await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Campo",
        section_type=SectionType.GENERAL,
        price_cents=12000,
        capacity=500,
    )
    assert general.capacity == 500
    assert general.max_per_order == 8

    with pytest.raises(SectionNotNumberedError):
        await inv_svc.list_seats(event_id=event.id, section_id=general.id, actor=owner)


@pytest.mark.asyncio
async def test_section_uniqueness_seat_limit_and_duplicates():
    _, inv_svc, owner, event, _, _ = await _setup_draft_event()

    await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Platea Baja",
        section_type=SectionType.GENERAL,
        price_cents=10000,
        capacity=100,
    )

    with pytest.raises(SectionAlreadyExistsError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="  platea baja ",
            section_type=SectionType.GENERAL,
            price_cents=10000,
            capacity=50,
        )

    with pytest.raises(SeatLimitExceededError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="Estadio Entero",
            section_type=SectionType.NUMBERED,
            price_cents=10000,
            rows=[RowSpec(row_label="A", count=3000), RowSpec(row_label="B", count=2001)],
        )

    with pytest.raises(DuplicateSeatError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="Dupes",
            section_type=SectionType.NUMBERED,
            price_cents=10000,
            rows=[RowSpec(row_label="A", count=3), RowSpec(row_label="A", count=2)],
        )

    with pytest.raises(ValidationError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="Bad General",
            section_type=SectionType.GENERAL,
            price_cents=10000,
            capacity=0,
        )

    with pytest.raises(ValidationError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="MaxTooHigh",
            section_type=SectionType.GENERAL,
            price_cents=10000,
            capacity=4,
            max_per_order=6,
        )


@pytest.mark.asyncio
async def test_draft_delete_published_immutability_and_general_capacity_adjustment():
    event_svc, inv_svc, owner, event, audit_log, outbox = await _setup_draft_event()

    temp_sec = await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Temporal",
        section_type=SectionType.GENERAL,
        price_cents=5000,
        capacity=20,
    )
    await inv_svc.delete_section(actor=owner, event_id=event.id, section_id=temp_sec.id)
    assert await inv_svc.list_sections(event_id=event.id, actor=owner) == []

    numbered = await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Platea",
        section_type=SectionType.NUMBERED,
        price_cents=20000,
        rows=[RowSpec(row_label="A", count=10)],
    )
    general = await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Campo",
        section_type=SectionType.GENERAL,
        price_cents=10000,
        capacity=100,
    )

    await event_svc.publish_event(actor=owner, event_id=event.id)

    # En PUBLISHED: no se agregan secciones, no se borran, no se modifica NUMBERED
    with pytest.raises(LayoutImmutableError):
        await inv_svc.add_section(
            actor=owner,
            event_id=event.id,
            name="Nueva",
            section_type=SectionType.GENERAL,
            price_cents=5000,
            capacity=10,
        )
    with pytest.raises(LayoutImmutableError):
        await inv_svc.delete_section(actor=owner, event_id=event.id, section_id=numbered.id)
    with pytest.raises(LayoutImmutableError):
        await inv_svc.update_section(
            actor=owner,
            event_id=event.id,
            section_id=numbered.id,
            price_cents=30000,
        )

    # En PUBLISHED: sí se ajusta capacidad de GENERAL
    updated_gen = await inv_svc.update_section(
        actor=owner,
        event_id=event.id,
        section_id=general.id,
        capacity=150,
        trace_id="t-cap",
    )
    assert updated_gen.capacity == 150
    assert any(e["event_type"] == "catalog.section.capacity_changed.v1" for e in outbox.events)
    assert any(r["action"] == "SECTION_CAPACITY_CHANGED" for r in audit_log.records)

    # En CANCELLED: todo bloqueado
    await event_svc.cancel_event(actor=owner, event_id=event.id)
    with pytest.raises(EventCancelledError):
        await inv_svc.update_section(
            actor=owner,
            event_id=event.id,
            section_id=general.id,
            capacity=200,
        )

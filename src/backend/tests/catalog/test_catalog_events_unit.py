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
    EventStatus,
    ParticipantData,
    Role,
    SectionType,
    VenueData,
)
from catalog_app.domain.exceptions import (
    EventCancelledError,
    EventNotFoundError,
    EventNotPublishableError,
    EventPublishedImmutableFieldsError,
    ForbiddenOwnershipError,
    InvalidStateTransitionError,
    ValidationError,
)


def _future_dates(days_ahead: int = 10) -> tuple[datetime, datetime]:
    start = datetime.now(UTC) + timedelta(days=days_ahead)
    return start, start + timedelta(hours=3)


def _sample_venue() -> VenueData:
    return VenueData(name="Estadio Único", address="Av. 25 y 532", city="La Plata")


def _build_services():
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
    return event_svc, inv_svc, audit_log, outbox


@pytest.mark.asyncio
async def test_create_event_sets_draft_and_owner():
    event_svc, _, _, _ = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts, ends = _future_dates()

    event = await event_svc.create_event(
        actor=owner,
        title="Recital Rock",
        description="Noche de rock",
        category="music",
        starts_at=starts,
        ends_at=ends,
        venue=_sample_venue(),
        participants=[ParticipantData(name="Banda X", role="headliner")],
    )

    assert event.status == EventStatus.DRAFT
    assert event.owner_id == owner.user_id
    assert event.venue.city == "La Plata"
    assert len(event.participants) == 1


@pytest.mark.asyncio
async def test_create_event_rejects_invalid_dates_and_participants_limit():
    event_svc, _, _, _ = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    past = datetime.now(UTC) - timedelta(hours=2)
    starts, ends = _future_dates()

    with pytest.raises(ValidationError):
        await event_svc.create_event(
            actor=owner,
            title="Pasado",
            description="",
            category="music",
            starts_at=past,
            ends_at=starts,
            venue=_sample_venue(),
        )

    with pytest.raises(ValidationError):
        await event_svc.create_event(
            actor=owner,
            title="Invertido",
            description="",
            category="music",
            starts_at=ends,
            ends_at=starts,
            venue=_sample_venue(),
        )

    with pytest.raises(ValidationError):
        await event_svc.create_event(
            actor=owner,
            title="Muchos",
            description="",
            category="music",
            starts_at=starts,
            ends_at=ends,
            venue=_sample_venue(),
            participants=[ParticipantData(name=f"P{i}", role="guest") for i in range(21)],
        )


@pytest.mark.asyncio
async def test_ownership_enforcement_and_admin_override_audit():
    event_svc, _, audit_log, _ = _build_services()
    owner_1 = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    owner_2 = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    admin = Actor(user_id=uuid4(), role=Role.ADMIN)
    starts, ends = _future_dates()

    event = await event_svc.create_event(
        actor=owner_1,
        title="Show Original",
        description="Desc",
        category="music",
        starts_at=starts,
        ends_at=ends,
        venue=_sample_venue(),
    )

    with pytest.raises(ForbiddenOwnershipError):
        await event_svc.update_event(actor=owner_2, event_id=event.id, title="Hack")

    updated = await event_svc.update_event(
        actor=admin,
        event_id=event.id,
        title="Editado por Admin",
        trace_id="trace-admin-1",
    )
    assert updated.title == "Editado por Admin"
    assert any(r["action"] == "ADMIN_OVERRIDE_EDIT" for r in audit_log.records)


@pytest.mark.asyncio
async def test_state_machine_publish_cancel_audit_and_outbox():
    event_svc, inv_svc, audit_log, outbox = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts, ends = _future_dates()

    event = await event_svc.create_event(
        actor=owner,
        title="Festival",
        description="Gran festival",
        category="music",
        starts_at=starts,
        ends_at=ends,
        venue=_sample_venue(),
    )

    # Sin secciones -> no se puede publicar
    with pytest.raises(EventNotPublishableError):
        await event_svc.publish_event(actor=owner, event_id=event.id)

    await inv_svc.add_section(
        actor=owner,
        event_id=event.id,
        name="Campo",
        section_type=SectionType.GENERAL,
        price_cents=15000,
        capacity=200,
    )

    published = await event_svc.publish_event(actor=owner, event_id=event.id, trace_id="t-pub")
    assert published.status == EventStatus.PUBLISHED
    assert published.published_at is not None
    assert any(e["event_type"] == "catalog.event.published.v1" for e in outbox.events)
    assert any(r["action"] == "EVENT_PUBLISHED" for r in audit_log.records)

    # Publicar de nuevo -> InvalidStateTransitionError
    with pytest.raises(InvalidStateTransitionError):
        await event_svc.publish_event(actor=owner, event_id=event.id)

    # En PUBLISHED no se puede cambiar starts_at ni venue
    new_starts, _ = _future_dates(20)
    with pytest.raises(EventPublishedImmutableFieldsError):
        await event_svc.update_event(actor=owner, event_id=event.id, starts_at=new_starts)
    with pytest.raises(EventPublishedImmutableFieldsError):
        await event_svc.update_event(
            actor=owner,
            event_id=event.id,
            venue=VenueData(name="Otro", address="Dir", city="CABA"),
        )

    # En PUBLISHED sí se puede cambiar description
    updated_pub = await event_svc.update_event(
        actor=owner,
        event_id=event.id,
        description="Descripción actualizada",
    )
    assert updated_pub.description == "Descripción actualizada"

    # Cancelar evento publicado
    cancelled = await event_svc.cancel_event(actor=owner, event_id=event.id, trace_id="t-can")
    assert cancelled.status == EventStatus.CANCELLED
    assert cancelled.cancelled_at is not None
    assert any(e["event_type"] == "catalog.event.cancelled.v1" for e in outbox.events)

    # En CANCELLED no se puede editar, publicar ni volver a cancelar
    with pytest.raises(EventCancelledError):
        await event_svc.update_event(actor=owner, event_id=event.id, title="No debería")
    with pytest.raises(InvalidStateTransitionError):
        await event_svc.publish_event(actor=owner, event_id=event.id)
    with pytest.raises(InvalidStateTransitionError):
        await event_svc.cancel_event(actor=owner, event_id=event.id)


@pytest.mark.asyncio
async def test_visibility_rules_public_vs_owner():
    event_svc, _, _, _ = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    client = Actor(user_id=uuid4(), role=Role.CLIENT)
    admin = Actor(user_id=uuid4(), role=Role.ADMIN)
    starts, ends = _future_dates()

    draft = await event_svc.create_event(
        actor=owner,
        title="Borrador Secreto",
        description="",
        category="theater",
        starts_at=starts,
        ends_at=ends,
        venue=_sample_venue(),
    )

    with pytest.raises(EventNotFoundError):
        await event_svc.get_event(event_id=draft.id, actor=None)
    with pytest.raises(EventNotFoundError):
        await event_svc.get_event(event_id=draft.id, actor=client)

    assert (await event_svc.get_event(event_id=draft.id, actor=owner)).id == draft.id
    assert (await event_svc.get_event(event_id=draft.id, actor=admin)).id == draft.id

"""Flag `requires_queue` del evento (spec catalog-events y catalog-event-relay): alta, edición, permisos y payloads."""

from uuid import uuid4

import pytest
from catalog.test_catalog_api import _event_payload, build_test_catalog_app
from catalog.test_catalog_events_unit import (
    _build_services,
    _future_dates,
    _mixed_published_event,
    _only,
    _sample_venue,
)
from catalog_app.domain.entities import Actor, Role
from catalog_app.domain.exceptions import EventCancelledError, ForbiddenRoleError
from httpx import ASGITransport, AsyncClient

from tests.shared.catalog_event_contract import PUBLISHED, UPDATED, assert_valid_catalog_payload

UPDATED_EVENT = UPDATED


async def _create(event_svc, owner, **kwargs):
    starts, ends = _future_dates()
    return await event_svc.create_event(
        actor=owner, title="Fest", description="d", category="MUSIC", starts_at=starts, ends_at=ends,
        venue=_sample_venue(), **kwargs,
    )


@pytest.mark.asyncio
async def test_por_defecto_el_evento_no_requiere_cola():
    event_svc, *_ = _build_services()

    event = await _create(event_svc, Actor(user_id=uuid4(), role=Role.EVENT_OWNER))

    assert event.requires_queue is False


@pytest.mark.asyncio
async def test_el_owner_puede_crear_un_evento_con_cola():
    event_svc, *_ = _build_services()

    event = await _create(event_svc, Actor(user_id=uuid4(), role=Role.EVENT_OWNER), requires_queue=True)

    assert event.requires_queue is True


@pytest.mark.asyncio
async def test_un_client_no_puede_crear_ni_editar_la_cola():
    event_svc, *_ = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    event = await _create(event_svc, owner)
    client = Actor(user_id=uuid4(), role=Role.CLIENT)

    with pytest.raises(ForbiddenRoleError):
        await _create(event_svc, client, requires_queue=True)
    with pytest.raises(ForbiddenRoleError):
        await event_svc.update_event(actor=client, event_id=event.id, requires_queue=True)


@pytest.mark.asyncio
async def test_un_admin_puede_activar_la_cola_de_un_evento_ajeno():
    event_svc, *_ = _build_services()
    event = await _create(event_svc, Actor(user_id=uuid4(), role=Role.EVENT_OWNER))

    updated = await event_svc.update_event(
        actor=Actor(user_id=uuid4(), role=Role.ADMIN), event_id=event.id, requires_queue=True
    )

    assert updated.requires_queue is True


@pytest.mark.asyncio
async def test_un_evento_cancelado_no_admite_cambiar_la_cola():
    event_svc, inv_svc, _, _ = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    event, _, _ = await _mixed_published_event(event_svc, inv_svc, owner)
    await event_svc.cancel_event(actor=owner, event_id=event.id)

    with pytest.raises(EventCancelledError):
        await event_svc.update_event(actor=owner, event_id=event.id, requires_queue=True)


@pytest.mark.asyncio
async def test_published_lleva_el_flag_en_el_payload():
    event_svc, inv_svc, _, outbox = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts, ends = _future_dates()
    event = await event_svc.create_event(
        actor=owner, title="Fest", description="d", category="MUSIC", starts_at=starts, ends_at=ends,
        venue=_sample_venue(), requires_queue=True,
    )
    from catalog_app.domain.entities import SectionType

    await inv_svc.add_section(
        actor=owner, event_id=event.id, name="Campo", section_type=SectionType.GENERAL, price_cents=1000, capacity=10
    )
    await event_svc.publish_event(actor=owner, event_id=event.id)

    (entry,) = _only(outbox, PUBLISHED)
    assert_valid_catalog_payload(PUBLISHED, entry["payload"])
    assert entry["payload"]["requires_queue"] is True


@pytest.mark.asyncio
async def test_activar_la_cola_en_un_evento_publicado_registra_updated_con_el_campo_cambiado():
    event_svc, inv_svc, _, outbox = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    event, _, _ = await _mixed_published_event(event_svc, inv_svc, owner)
    assert _only(outbox, PUBLISHED)[0]["payload"]["requires_queue"] is False

    await event_svc.update_event(actor=owner, event_id=event.id, requires_queue=True, trace_id="t-q")

    (entry,) = _only(outbox, UPDATED_EVENT)
    assert_valid_catalog_payload(UPDATED_EVENT, entry["payload"])
    assert entry["payload"]["requires_queue"] is True
    assert entry["payload"]["changed_fields"] == ["requires_queue"]


@pytest.mark.asyncio
async def test_repetir_el_mismo_valor_o_editar_un_borrador_no_registra_updated():
    event_svc, inv_svc, _, outbox = _build_services()
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    draft = await _create(event_svc, owner)
    await event_svc.update_event(actor=owner, event_id=draft.id, requires_queue=True)
    published, _, _ = await _mixed_published_event(event_svc, inv_svc, owner)

    await event_svc.update_event(actor=owner, event_id=published.id, requires_queue=False)

    assert _only(outbox, UPDATED_EVENT) == []


@pytest.mark.asyncio
async def test_la_api_acepta_y_devuelve_requires_queue():
    app, factory, *_ = build_test_catalog_app()
    headers = {"Authorization": f"Bearer {factory.mint(sub=str(uuid4()), role='event_owner')}"}
    client_headers = {"Authorization": f"Bearer {factory.mint(sub=str(uuid4()), role='client')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
        default = await client.post("/events", json=_event_payload(), headers=headers)
        with_queue = await client.post("/events", json={**_event_payload(), "requires_queue": True}, headers=headers)
        patched = await client.patch(
            f"/events/{default.json()['id']}", json={"requires_queue": True}, headers=headers
        )
        forbidden = await client.patch(
            f"/events/{default.json()['id']}", json={"requires_queue": False}, headers=client_headers
        )
        listing = await client.get("/events/mine", headers=headers)

    assert default.status_code == 201 and default.json()["requires_queue"] is False
    assert with_queue.json()["requires_queue"] is True
    assert patched.status_code == 200 and patched.json()["requires_queue"] is True
    assert forbidden.status_code == 403
    assert {e["requires_queue"] for e in listing.json()["items"]} == {True}

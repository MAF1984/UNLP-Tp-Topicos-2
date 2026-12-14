"""Proyección de `requires_queue` en `event_sale` (spec ticketing-admission-control), con los fakes en memoria."""

import uuid
from datetime import datetime, timedelta

import pytest

from tests.shared.catalog_event_samples import EVENT_ID, OCCURRED_AT, envelope_for, published_payload
from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from ticketing_app.application.catalog_contract import InvalidCatalogEvent, parse_catalog_event
from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
from ticketing_app.application.event_consumer import process_event
from ticketing_app.domain.errors import EventNotProjected

PUBLISHED = "catalog.event.published.v1"
UPDATED = "catalog.event.updated.v1"
CANCELLED = "catalog.event.cancelled.v1"
CONSUMER = "ticketing.catalog-events"
T0 = datetime.fromisoformat(OCCURRED_AT)
EVENT = uuid.UUID(EVENT_ID)


def at(minutes: int) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def db():
    return InMemoryDb()


@pytest.fixture
def uow(db, clock):
    return lambda: FakeUnitOfWork(db, clock)


async def deliver(uow, envelope):
    return await process_event(uow, envelope, CONSUMER, CatalogEventsHandler().handle)


def published(requires_queue, minutes=0):
    payload = published_payload()
    if requires_queue is None:
        payload.pop("requires_queue", None)
    else:
        payload["requires_queue"] = requires_queue
    return envelope_for(PUBLISHED, payload, occurred_at=at(minutes))


def updated(requires_queue, minutes):
    return envelope_for(UPDATED, {"event_id": EVENT_ID, "status": "PUBLISHED", "requires_queue": requires_queue,
                                  "changed_fields": ["requires_queue"]}, occurred_at=at(minutes))


@pytest.mark.asyncio
async def test_published_con_cola_la_proyecta(db, uow):
    await deliver(uow, published(True))

    assert db.event_sales[EVENT].requires_queue is True


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [False, None])
async def test_published_sin_cola_o_sin_el_campo_se_asume_sin_cola(db, uow, flag):
    await deliver(uow, published(flag))

    assert db.event_sales[EVENT].requires_queue is False


@pytest.mark.asyncio
async def test_updated_cambia_el_flag_y_uno_mas_viejo_no_lo_revierte(db, uow):
    await deliver(uow, published(True, minutes=0))
    await deliver(uow, updated(False, minutes=10))
    assert db.event_sales[EVENT].requires_queue is False

    await deliver(uow, updated(True, minutes=5))  # llega tarde: más viejo que el aplicado

    assert db.event_sales[EVENT].requires_queue is False


@pytest.mark.asyncio
async def test_updated_no_pisa_el_guardado_de_estado_de_published_ni_de_cancelled(db, uow):
    await deliver(uow, published(False, minutes=0))
    await deliver(uow, updated(True, minutes=10))

    sale = db.event_sales[EVENT]
    assert sale.requires_queue is True and sale.last_event_at == T0  # la línea de tiempo del estado queda intacta


@pytest.mark.asyncio
async def test_updated_antes_que_published_se_reintenta_y_luego_se_aplica(db, uow):
    with pytest.raises(EventNotProjected):
        await deliver(uow, updated(True, minutes=10))
    assert len(db.inbox) == 0  # el rollback deshizo el inbox: la reentrega lo vuelve a intentar

    await deliver(uow, published(False, minutes=0))
    await deliver(uow, updated(True, minutes=10))  # la reentrega

    assert db.event_sales[EVENT].requires_queue is True


@pytest.mark.asyncio
async def test_published_entregado_dos_veces_conserva_un_updated_posterior(db, uow):
    message = published(False, minutes=0)
    await deliver(uow, message)
    await deliver(uow, updated(True, minutes=10))

    assert await deliver(uow, message) is False  # duplicado: sin efecto
    assert db.event_sales[EVENT].requires_queue is True


def test_el_contrato_rechaza_un_requires_queue_que_no_es_booleano():
    payload = published_payload()
    payload["requires_queue"] = "si"

    with pytest.raises(InvalidCatalogEvent):
        parse_catalog_event(envelope_for(PUBLISHED, payload))


def test_el_contrato_lee_requires_queue_de_published_y_updated():
    pub = parse_catalog_event(published(True))
    upd = parse_catalog_event(updated(True, 1))
    sin_campo = parse_catalog_event(published(None))

    assert (pub.requires_queue, upd.requires_queue, sin_campo.requires_queue) == (True, True, False)

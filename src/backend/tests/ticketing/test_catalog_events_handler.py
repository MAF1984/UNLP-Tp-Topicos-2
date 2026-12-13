"""CatalogEventsHandler (design D6-D8) con los fakes en memoria."""

import logging
import uuid
from datetime import datetime, timedelta

import pytest

from tests.shared.catalog_event_samples import (
    EVENT_ID,
    GENERAL_SECTION_ID,
    OCCURRED_AT,
    envelope_for,
    seat_id,
)
from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from ticketing_app.application.event_consumer import process_event
from ticketing_app.application.ports import CapacityChangeStatus, EventSaleStatus
from ticketing_app.domain.ids import SeatId, ZoneId

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY = "catalog.section.capacity_changed.v1"
CONSUMER = "ticketing.catalog-events"
T0 = datetime.fromisoformat(OCCURRED_AT)
EVENT = uuid.UUID(EVENT_ID)
ZONE = ZoneId(uuid.UUID(GENERAL_SECTION_ID))


@pytest.fixture
def db():
    return InMemoryDb()


@pytest.fixture
def uow(db, clock):
    return lambda: FakeUnitOfWork(db, clock)


@pytest.fixture
def handler():
    from ticketing_app.application.catalog_events_handler import CatalogEventsHandler

    return CatalogEventsHandler()


async def deliver(uow, handler, envelope):
    return await process_event(uow, envelope, CONSUMER, handler.handle)


def at(minutes: int) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


@pytest.mark.asyncio
async def test_published_proyecta_event_sale_asientos_y_zona(db, uow, handler):
    """
    GIVEN un published con una sección NUMBERED de 3 asientos y una GENERAL de 500
    WHEN lo procesa el handler
    THEN el evento queda ON_SALE con el occurred_at del envelope, los asientos conocidos con el precio de su sección
         y la zona 500/500
    """
    await deliver(uow, handler, envelope_for(PUBLISHED))

    sale = db.event_sales[EVENT]
    assert (sale.status, sale.last_event_at) == (EventSaleStatus.ON_SALE, T0)
    assert {k for k in db.seat_known} == {(EVENT, SeatId(uuid.UUID(seat_id(n)))) for n in (1, 2, 3)}
    assert set(db.seat_known.values()) == {150000}
    assert (db.zone_capacity[ZONE], db.zone_available[ZONE], db.zone_price[ZONE]) == (500, 500, 80000)


@pytest.mark.asyncio
async def test_published_entregado_tres_veces_produce_un_solo_efecto(db, uow, handler):
    envelope = envelope_for(PUBLISHED)
    results = [await deliver(uow, handler, envelope) for _ in range(3)]

    assert results == [True, False, False]
    assert len(db.event_sales) == 1 and len(db.seat_known) == 3 and len(db.inbox) == 1


@pytest.mark.asyncio
async def test_cancelled_marca_cancelled_sin_borrar_inventario(db, uow, handler):
    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    await deliver(uow, handler, envelope_for(CANCELLED, occurred_at=at(5)))

    assert db.event_sales[EVENT].status == EventSaleStatus.CANCELLED
    assert db.event_sales[EVENT].last_event_at == T0 + timedelta(minutes=5)
    assert len(db.seat_known) == 3 and db.zone_capacity[ZONE] == 500


@pytest.mark.asyncio
async def test_cancelled_de_un_evento_nunca_proyectado_crea_cancelled_sin_inventario(db, uow, handler):
    await deliver(uow, handler, envelope_for(CANCELLED))

    assert db.event_sales[EVENT].status == EventSaleStatus.CANCELLED
    assert db.seat_known == {} and db.zone_capacity == {}


@pytest.mark.asyncio
async def test_published_atrasado_tras_cancelled_no_reabre_la_venta(db, uow, handler):
    """
    GIVEN un evento CANCELLED con occurred_at T2
    WHEN llega un published con occurred_at T1 < T2
    THEN se registra en el inbox pero no cambia event_sale ni crea inventario, y no falla
    """
    await deliver(uow, handler, envelope_for(CANCELLED, occurred_at=at(5)))
    delayed = envelope_for(PUBLISHED, occurred_at=at(1))

    assert await deliver(uow, handler, delayed) is True

    assert db.event_sales[EVENT].status == EventSaleStatus.CANCELLED
    assert db.seat_known == {} and db.zone_capacity == {}
    assert (delayed["message_id"], CONSUMER) in db.inbox


@pytest.mark.asyncio
async def test_capacity_changed_aplica_el_ajuste_a_la_zona(db, uow, handler):
    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    await deliver(uow, handler, envelope_for(CAPACITY, occurred_at=at(1)))  # 500 -> 650

    assert (db.zone_capacity[ZONE], db.zone_available[ZONE]) == (650, 650)


@pytest.mark.asyncio
async def test_capacity_changed_bajo_held_mas_sold_deja_lo_retenido_y_avisa(db, uow, handler, caplog):
    """
    GIVEN una zona 500 con 430 retenidos o vendidos (available 70)
    WHEN llega new_capacity 300
    THEN capacity 430, available 0 y un WARNING con event_id, section_id, new_capacity y held + sold
    """
    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    db.zone_available[ZONE] = 70
    payload = {"event_id": EVENT_ID, "section_id": GENERAL_SECTION_ID, "previous_capacity": 500, "new_capacity": 300}

    with caplog.at_level(logging.WARNING, logger="ticketing.catalog_events"):
        await deliver(uow, handler, envelope_for(CAPACITY, payload, occurred_at=at(1)))

    assert (db.zone_capacity[ZONE], db.zone_available[ZONE]) == (430, 0)
    message = " ".join(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    for expected in (EVENT_ID, GENERAL_SECTION_ID, "300", "430"):
        assert expected in message


@pytest.mark.asyncio
async def test_capacity_changed_antes_de_published_falla_y_no_deja_inbox(db, uow, handler):
    """
    GIVEN un capacity_changed que llega antes que la publicación
    WHEN lo procesa el handler
    THEN lanza SectionNotProjected (transitoria), no deja fila de inbox, y reentregado tras el published se aplica
    """
    from ticketing_app.domain.errors import SectionNotProjected

    envelope = envelope_for(CAPACITY, occurred_at=at(1))
    with pytest.raises(SectionNotProjected):
        await deliver(uow, handler, envelope)
    assert db.inbox == set()

    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    assert await deliver(uow, handler, envelope) is True
    assert db.zone_capacity[ZONE] == 650


@pytest.mark.asyncio
async def test_capacity_changed_obsoleto_se_ignora_sin_error(db, uow, handler):
    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    await deliver(uow, handler, envelope_for(CAPACITY, occurred_at=at(5)))
    older = {"event_id": EVENT_ID, "section_id": GENERAL_SECTION_ID, "previous_capacity": 500, "new_capacity": 100}

    assert await deliver(uow, handler, envelope_for(CAPACITY, older, occurred_at=at(2))) is True
    assert db.zone_capacity[ZONE] == 650


@pytest.mark.asyncio
async def test_updated_no_modifica_nada_pero_queda_en_el_inbox(db, uow, handler):
    await deliver(uow, handler, envelope_for(PUBLISHED, occurred_at=at(0)))
    before = db.snapshot()
    envelope = envelope_for(UPDATED, occurred_at=at(1))

    assert await deliver(uow, handler, envelope) is True

    after = db.snapshot()
    for name in ("event_sales", "seat_known", "zone_capacity", "zone_available", "zone_price"):
        assert after[name] == before[name]
    assert (envelope["message_id"], CONSUMER) in db.inbox


@pytest.mark.asyncio
async def test_un_payload_invalido_falla_y_no_deja_inbox(db, uow, handler):
    from ticketing_app.application.catalog_contract import InvalidCatalogEvent

    envelope = envelope_for(PUBLISHED)
    del envelope["payload"]["sections"]

    with pytest.raises(InvalidCatalogEvent):
        await deliver(uow, handler, envelope)
    assert db.inbox == set() and db.event_sales == {}


@pytest.mark.asyncio
async def test_si_el_efecto_falla_a_mitad_no_queda_inventario_parcial(db, uow, handler, monkeypatch):
    async def boom(self, event_id, sections):
        raise RuntimeError("falla del efecto")

    monkeypatch.setattr("tests.ticketing.fakes_ticketing.FakeCatalogProjection.project_sections", boom)

    with pytest.raises(RuntimeError):
        await deliver(uow, handler, envelope_for(PUBLISHED))

    assert db.inbox == set() and db.event_sales == {} and db.seat_known == {}


def test_capacity_change_status_es_el_del_puerto():
    assert {s.value for s in CapacityChangeStatus} == {"APPLIED", "STALE", "NOT_PROJECTED"}

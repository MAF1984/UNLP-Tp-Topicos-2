"""GET /events/{event_id}/availability (spec ticketing-availability) contra PostgreSQL real."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from tests.ticketing.contract_catalog_projection import T1, general, numbered
from tests.ticketing.support_ticketing import assert_error, insert_allocation, open_client
from ticketing_app.application.ports import EventSaleStatus


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


async def project(pg_uow, sections, status=EventSaleStatus.ON_SALE) -> uuid.UUID:
    event_id = uuid.uuid4()
    async with pg_uow() as uow:
        await uow.catalog.upsert_event_sale(event_id, status, T1)
        await uow.catalog.project_sections(event_id, sections)
    return event_id


async def zone_hold(engine, zone_id, qty, status, held_until, event_id=None, adjust_available=True):
    async with engine.begin() as conn:
        hold_id = uuid.uuid4()
        await conn.execute(
            text("INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version) "
                 "VALUES (:h, :u, :e, :s, :t, 0, 1)"),
            {"h": hold_id, "u": uuid.uuid4(), "e": event_id or uuid.uuid4(), "s": status, "t": held_until},
        )
        await conn.execute(
            text("INSERT INTO zone_hold (hold_id, zone_id, qty, status, held_until) VALUES (:h, :z, :q, :s, :t)"),
            {"h": hold_id, "z": zone_id, "q": qty, "s": status, "t": held_until},
        )
        if adjust_available:
            await conn.execute(
                text("UPDATE zone_inventory SET available = available - :q WHERE zone_id = :z"), {"q": qty, "z": zone_id}
            )


def by_id(body):
    return {s["section_id"]: s for s in body["sections"]}


@pytest.mark.asyncio
async def test_evento_mixto_con_ventas_y_holds(pg_uow, engine, clock, make_app):
    """
    GIVEN NUMBERED de 4 asientos (1 SOLD, 1 HELD vigente) y GENERAL de 500 con 20 entradas retenidas
    WHEN un visitante anónimo consulta la disponibilidad
    THEN NUMBERED capacity 4 / available 2 y GENERAL capacity 500 / available 480, status ON_SALE
    """
    platea, campo = numbered(seats=4), general(capacity=500)
    event_id = await project(pg_uow, [platea, campo])
    future = clock.now() + timedelta(minutes=5)
    await insert_allocation(engine, event_id=str(event_id), seat_id=str(platea.seats[0].seat_id), status="SOLD",
                            held_until=future)
    await insert_allocation(engine, event_id=str(event_id), seat_id=str(platea.seats[1].seat_id), status="HELD",
                            held_until=future)
    await zone_hold(engine, campo.section_id, 20, "HELD", future)

    async with open_client(make_app(), user=None) as client:
        resp = await client.get(f"/events/{event_id}/availability")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["event_id"] == str(event_id) and body["status"] == "ON_SALE"
    sections = by_id(body)
    assert (sections[str(platea.section_id)]["type"], sections[str(platea.section_id)]["capacity"],
            sections[str(platea.section_id)]["available"]) == ("NUMBERED", 4, 2)
    assert (sections[str(campo.section_id)]["capacity"], sections[str(campo.section_id)]["available"]) == (500, 480)
    assert "unavailable_seat_ids" not in sections[str(platea.section_id)]


@pytest.mark.asyncio
async def test_calculo_por_modalidad_con_zona_vencida_sin_expirar(pg_uow, engine, clock, make_app):
    """
    GIVEN NUMBERED de 10 con 3 asignaciones activas y GENERAL con available = 40 y un zone_hold HELD vencido de 5
    WHEN se consulta
    THEN NUMBERED available 7 y GENERAL available 45
    """
    platea, campo = numbered(seats=10), general(capacity=100)
    event_id = await project(pg_uow, [platea, campo])
    future = clock.now() + timedelta(minutes=5)
    for seat in platea.seats[:3]:
        await insert_allocation(engine, event_id=str(event_id), seat_id=str(seat.seat_id), status="HELD",
                                held_until=future)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE zone_inventory SET available = 40 WHERE zone_id = :z"), {"z": campo.section_id})
    await zone_hold(engine, campo.section_id, 5, "HELD", clock.now() - timedelta(minutes=1), adjust_available=False)

    async with open_client(make_app(), user=None) as client:
        body = (await client.get(f"/events/{event_id}/availability")).json()

    sections = by_id(body)
    assert sections[str(platea.section_id)]["available"] == 7 and sections[str(platea.section_id)]["capacity"] == 10
    assert sections[str(campo.section_id)]["available"] == 45


@pytest.mark.asyncio
async def test_un_hold_vencido_cuenta_como_disponible(pg_uow, engine, clock, make_app):
    platea = numbered(seats=2)
    event_id = await project(pg_uow, [platea])
    await insert_allocation(engine, event_id=str(event_id), seat_id=str(platea.seats[0].seat_id), status="HELD",
                            held_until=clock.now() - timedelta(seconds=1))

    async with open_client(make_app(), user=None) as client:
        body = (await client.get(f"/events/{event_id}/availability?include=seats")).json()

    section = by_id(body)[str(platea.section_id)]
    assert section["available"] == 2 and section["unavailable_seat_ids"] == []


@pytest.mark.asyncio
async def test_evento_cancelado_informa_cero_disponible(pg_uow, make_app):
    platea, campo = numbered(seats=3), general(capacity=50)
    event_id = await project(pg_uow, [platea, campo], status=EventSaleStatus.CANCELLED)

    async with open_client(make_app(), user=None) as client:
        resp = await client.get(f"/events/{event_id}/availability")

    body = resp.json()
    assert resp.status_code == 200 and body["status"] == "CANCELLED"
    assert [s["available"] for s in body["sections"]] == [0, 0]
    assert sorted(s["capacity"] for s in body["sections"]) == [3, 50]


@pytest.mark.asyncio
async def test_evento_desconocido_responde_404_y_uuid_invalido_422(make_app):
    async with open_client(make_app(), user=None) as client:
        unknown = await client.get(f"/events/{uuid.uuid4()}/availability")
        invalid = await client.get("/events/no-es-un-uuid/availability")
        bad_include = await client.get(f"/events/{uuid.uuid4()}/availability?include=otra")

    assert_error(unknown, 404, "EVENT_NOT_FOUND")
    assert_error(invalid, 422, "VALIDATION_ERROR")
    assert_error(bad_include, 422, "VALIDATION_ERROR")


@pytest.mark.asyncio
async def test_include_seats_lista_los_asientos_no_disponibles(pg_uow, engine, clock, make_app):
    """
    GIVEN una sección NUMBERED con 1 asiento SOLD y 1 HELD vigente
    WHEN se consulta con include=seats
    THEN unavailable_seat_ids contiene exactamente esos dos; la GENERAL no lleva el arreglo
    """
    platea, campo = numbered(seats=4), general(capacity=10)
    event_id = await project(pg_uow, [platea, campo])
    future = clock.now() + timedelta(minutes=5)
    sold, held = platea.seats[0].seat_id, platea.seats[2].seat_id
    await insert_allocation(engine, event_id=str(event_id), seat_id=str(sold), status="SOLD", held_until=future)
    await insert_allocation(engine, event_id=str(event_id), seat_id=str(held), status="HELD", held_until=future)

    async with open_client(make_app(), user=None) as client:
        body = (await client.get(f"/events/{event_id}/availability", params={"include": "seats"})).json()

    sections = by_id(body)
    assert sorted(sections[str(platea.section_id)]["unavailable_seat_ids"]) == sorted([str(sold), str(held)])
    assert "unavailable_seat_ids" not in sections[str(campo.section_id)]


@pytest.mark.asyncio
async def test_no_exige_autenticacion_y_no_filtra_otros_eventos(pg_uow, make_app):
    first = await project(pg_uow, [numbered(seats=2)])
    second = await project(pg_uow, [numbered(seats=5), general(capacity=7)])

    async with open_client(make_app(), user=None) as client:
        one = (await client.get(f"/events/{first}/availability")).json()
        two = (await client.get(f"/events/{second}/availability")).json()

    assert len(one["sections"]) == 1 and len(two["sections"]) == 2

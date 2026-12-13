"""Adaptador PostgreSQL de CatalogProjection (design D6-D9): proyección, idempotencia, lotes y capacidad."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tests.ticketing.contract_catalog_projection import (
    T0,
    T1,
    T2,
    check_capacity_change,
    check_event_sale_ordering,
    check_project_sections_is_idempotent,
    check_requires_queue_projection,
    general,
    numbered,
)
from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import scalar
from ticketing_app.application.ports import CapacityChangeStatus, ProjectedSeat, ProjectedSection


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "check",
    [check_event_sale_ordering, check_project_sections_is_idempotent, check_capacity_change, check_requires_queue_projection],
)
async def test_el_adaptador_postgres_cumple_el_contrato_de_catalog_projection(pg_uow, check):
    """
    GIVEN el adaptador PostgreSQL de CatalogProjection
    WHEN se ejecuta el contrato compartido con el fake
    THEN lo cumple
    """
    await check(pg_uow)


@pytest.mark.asyncio
async def test_proyecta_un_evento_mixto(pg_uow, engine):
    """
    GIVEN una sección NUMBERED de 4 asientos y una GENERAL de capacidad 500
    WHEN se proyecta el evento
    THEN hay 2 inventory_section con tipo, precio y moneda, 4 seat con sus ids, fila y número, y una zona 500/500
    """
    event_id = uuid.uuid4()
    platea, campo = numbered(seats=4, price=150000), general(capacity=500, price=80000)
    async with pg_uow() as uow:
        await uow.catalog.project_sections(event_id, [platea, campo])

    assert await scalar(engine, "SELECT count(*) FROM inventory_section WHERE event_id = :e", e=event_id) == 2
    assert await scalar(engine, "SELECT type FROM inventory_section WHERE section_id = :s", s=platea.section_id) == "NUMBERED"
    assert await scalar(engine, "SELECT price_minor FROM inventory_section WHERE section_id = :s", s=campo.section_id) == 80000
    assert await scalar(engine, "SELECT currency FROM inventory_section WHERE section_id = :s", s=campo.section_id) == "ARS"
    assert await scalar(engine, "SELECT count(*) FROM seat WHERE section_id = :s", s=platea.section_id) == 4
    seat = platea.seats[2]
    assert await scalar(engine, "SELECT row || number::text FROM seat WHERE seat_id = :i", i=seat.seat_id) == "A3"
    assert await scalar(engine, "SELECT capacity FROM zone_inventory WHERE zone_id = :z", z=campo.section_id) == 500
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=campo.section_id) == 500


@pytest.mark.asyncio
async def test_proyectar_dos_veces_no_duplica_filas(pg_uow, engine):
    """
    GIVEN un evento ya proyectado
    WHEN se proyecta de nuevo el mismo evento
    THEN no hay filas duplicadas ni error y no se pisa el cupo ya consumido de la zona
    """
    event_id = uuid.uuid4()
    platea, campo = numbered(seats=3), general(capacity=100)
    async with pg_uow() as uow:
        await uow.catalog.project_sections(event_id, [platea, campo])
    async with pg_uow() as uow:
        await uow.catalog.project_sections(event_id, [platea, campo])

    assert await scalar(engine, "SELECT count(*) FROM inventory_section WHERE event_id = :e", e=event_id) == 2
    assert await scalar(engine, "SELECT count(*) FROM seat") == 3
    assert await scalar(engine, "SELECT count(*) FROM zone_inventory") == 1


@pytest.mark.asyncio
async def test_5000_asientos_se_insertan_en_una_transaccion_con_lotes(pg_uow, engine, monkeypatch):
    """
    GIVEN una sección NUMBERED de 5.000 asientos y lotes de 2.000 filas
    WHEN se proyecta
    THEN quedan las 5.000 filas en una sola transacción, con una sentencia por lote (no una por asiento)
    """
    from ticketing_app.infrastructure.adapters.postgres import catalog_projection

    monkeypatch.setattr(catalog_projection, "SEAT_BATCH_SIZE", 2000)
    statements = []
    from sqlalchemy import event as sa_event

    @sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
    def count_inserts(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO SEAT"):
            statements.append(statement)

    section = ProjectedSection(
        section_id=uuid.uuid4(), type="NUMBERED", price_minor=1000, currency="ARS",
        seats=tuple(ProjectedSeat(uuid.uuid4(), f"R{n // 100}", n % 100 + 1) for n in range(5000)),
    )
    async with pg_uow() as uow:
        await uow.catalog.project_sections(uuid.uuid4(), [section])

    assert await scalar(engine, "SELECT count(*) FROM seat WHERE section_id = :s", s=section.section_id) == 5000
    assert len(statements) == 3  # 2.000 + 2.000 + 1.000


@pytest.mark.asyncio
async def test_si_la_transaccion_falla_no_queda_inventario_parcial(pg_uow, engine):
    """
    GIVEN una proyección que falla después de insertar las secciones
    WHEN la transacción se revierte
    THEN no queda ninguna sección, asiento ni zona
    """
    with pytest.raises(RuntimeError):
        async with pg_uow() as uow:
            await uow.catalog.project_sections(uuid.uuid4(), [numbered(seats=3), general()])
            raise RuntimeError("falla del efecto")
    assert await scalar(engine, "SELECT count(*) FROM inventory_section") == 0
    assert await scalar(engine, "SELECT count(*) FROM seat") == 0
    assert await scalar(engine, "SELECT count(*) FROM zone_inventory") == 0


@pytest.mark.asyncio
async def test_event_sale_guarda_last_event_at_y_updated_at(pg_uow, engine, clock):
    from ticketing_app.application.ports import EventSaleStatus

    event_id = uuid.uuid4()
    async with pg_uow() as uow:
        await uow.catalog.upsert_event_sale(event_id, EventSaleStatus.ON_SALE, T1)
    assert await scalar(engine, "SELECT last_event_at FROM event_sale WHERE event_id = :e", e=event_id) == T1
    assert await scalar(engine, "SELECT updated_at FROM event_sale WHERE event_id = :e", e=event_id) == clock.now()


async def _zone(engine, capacity: int, available: int) -> uuid.UUID:
    from sqlalchemy import text

    zone_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO zone_inventory (zone_id, capacity, available) VALUES (:z, :c, :a)"),
            {"z": zone_id, "c": capacity, "a": available},
        )
    return zone_id


async def _zone_hold(engine, zone_id: uuid.UUID, qty: int, status: str) -> None:
    from sqlalchemy import text

    hold_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version) "
                 "VALUES (:h, :u, :e, :s, :t, 0, 1)"),
            {"h": hold_id, "u": uuid.uuid4(), "e": uuid.uuid4(), "s": status, "t": datetime(2030, 1, 1, tzinfo=UTC)},
        )
        await conn.execute(
            text("INSERT INTO zone_hold (hold_id, zone_id, qty, status, held_until) VALUES (:h, :z, :q, :s, :t)"),
            {"h": hold_id, "z": zone_id, "q": qty, "s": status, "t": datetime(2030, 1, 1, tzinfo=UTC)},
        )


@pytest.mark.asyncio
async def test_aumento_de_capacidad_suma_la_diferencia_a_available(pg_uow, engine):
    """
    GIVEN una zona con capacity 500 y available 120
    WHEN llega new_capacity 650
    THEN queda capacity 650 y available 270, y registra capacity_event_at
    """
    zone = await _zone(engine, 500, 120)
    await _zone_hold(engine, zone, 380, "SOLD")
    async with pg_uow() as uow:
        result = await uow.catalog.change_zone_capacity(zone, 650, T1)

    assert (result.status, result.capacity, result.available) == (CapacityChangeStatus.APPLIED, 650, 270)
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=zone) == 270
    assert await scalar(engine, "SELECT capacity_event_at FROM zone_inventory WHERE zone_id = :z", z=zone) == T1
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_reduccion_normal_resta_de_available(pg_uow, engine):
    zone = await _zone(engine, 500, 120)
    await _zone_hold(engine, zone, 380, "SOLD")
    async with pg_uow() as uow:
        result = await uow.catalog.change_zone_capacity(zone, 450, T1)

    assert (result.capacity, result.available) == (450, 70)
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_reduccion_por_debajo_de_held_mas_sold_deja_capacity_igual_a_lo_retenido(pg_uow, engine):
    """
    GIVEN capacity 500, held 30, sold 400, available 70
    WHEN llega new_capacity 300
    THEN queda capacity 430 y available 0 y se mantiene el invariante (el WARNING con event_id lo emite el handler)
    """
    zone = await _zone(engine, 500, 70)
    await _zone_hold(engine, zone, 30, "HELD")
    await _zone_hold(engine, zone, 400, "SOLD")
    async with pg_uow() as uow:
        result = await uow.catalog.change_zone_capacity(zone, 300, T1)

    assert (result.status, result.capacity, result.available) == (CapacityChangeStatus.APPLIED, 430, 0)
    assert await scalar(engine, "SELECT capacity FROM zone_inventory WHERE zone_id = :z", z=zone) == 430
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=zone) == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_un_cambio_atrasado_no_revierte_uno_mas_nuevo(pg_uow, engine):
    zone = await _zone(engine, 100, 100)
    async with pg_uow() as uow:
        await uow.catalog.change_zone_capacity(zone, 200, T2)
        stale = await uow.catalog.change_zone_capacity(zone, 150, T1)

    assert stale.status == CapacityChangeStatus.STALE
    assert await scalar(engine, "SELECT capacity FROM zone_inventory WHERE zone_id = :z", z=zone) == 200
    assert T0 < T1 < T2 and timedelta(0) < T2 - T1

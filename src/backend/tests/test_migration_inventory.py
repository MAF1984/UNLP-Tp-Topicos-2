"""Tarea 5.1: migración de inventario y holds (D4): columnas del contrato de los tests, índice parcial y CHECK."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.support_ticketing import USER_A, only_ticketing

pytestmark = only_ticketing

EXPECTED = {
    "inventory_section": {"section_id", "event_id", "type", "price_minor", "currency"},
    "seat": {"seat_id", "section_id", "row", "number"},
    "zone_inventory": {"zone_id", "capacity", "available"},
    "hold": {"hold_id", "user_id", "event_id", "status", "held_until", "extension_count", "version", "currency"},
    "seat_allocation": {"hold_id", "event_id", "seat_id", "status", "held_until", "unit_price_minor"},
    "zone_hold": {"hold_id", "zone_id", "qty", "status", "held_until", "unit_price_minor"},
}
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


async def _columns(engine, table):
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'ticketing' AND table_name = :t"),
            {"t": table},
        )
        return {r[0]: (r[1], r[2]) for r in rows}


@pytest.mark.asyncio
@pytest.mark.parametrize("table", sorted(EXPECTED))
async def test_la_migracion_crea_las_tablas_con_las_columnas_del_contrato(engine, table):
    """
    GIVEN la migración aplicada en ticketera_test
    WHEN se consultan las columnas de {table}
    THEN contiene las columnas fijadas en D4 (incluida la copia del precio)
    """
    columns = await _columns(engine, table)
    assert EXPECTED[table] <= set(columns), f"faltan {EXPECTED[table] - set(columns)}"


@pytest.mark.asyncio
async def test_la_copia_del_precio_es_nullable_y_los_ids_son_uuid(engine):
    """
    GIVEN las columnas de la copia del precio (D4)
    WHEN se inspeccionan sus tipos
    THEN currency y unit_price_minor admiten NULL (INSERT a mano de los tests) y los ids son uuid
    """
    hold = await _columns(engine, "hold")
    allocation = await _columns(engine, "seat_allocation")
    assert hold["currency"][1] == "YES" and allocation["unit_price_minor"][1] == "YES"
    assert hold["hold_id"][0] == "uuid" and hold["held_until"][0] == "timestamp with time zone"


async def _seed_hold_and_seat(conn, event, seat, hold, status="HELD"):
    await conn.execute(
        text("INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version) "
             "VALUES (:h, :u, :e, :s, :t, 0, 1)"),
        {"h": hold, "u": USER_A, "e": event, "s": status, "t": NOW},
    )


@pytest.mark.asyncio
async def test_el_indice_parcial_impide_dos_asignaciones_activas(engine):
    """
    GIVEN una asignación HELD de un asiento
    WHEN se inserta otra HELD o SOLD del mismo (evento, asiento)
    THEN falla por uq_seat_active; con una EXPIRED o RELEASED anterior sí se permite
    """
    event, seat = str(uuid.uuid4()), str(uuid.uuid4())
    holds = [str(uuid.uuid4()) for _ in range(4)]
    section = str(uuid.uuid4())
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO inventory_section VALUES (:s, :e, 'NUMBERED', 100, 'ARS')"), {"s": section, "e": event})
        await conn.execute(text("INSERT INTO seat VALUES (:id, :s, 'A', 1)"), {"id": seat, "s": section})
        for h in holds:
            await _seed_hold_and_seat(conn, event, seat, h)
        insert = text("INSERT INTO seat_allocation (hold_id, event_id, seat_id, status, held_until) VALUES (:h, :e, :s, :st, :t)")
        await conn.execute(insert, {"h": holds[0], "e": event, "s": seat, "st": "EXPIRED", "t": NOW})
        await conn.execute(insert, {"h": holds[1], "e": event, "s": seat, "st": "HELD", "t": NOW})  # activa
    for status, hold in (("HELD", holds[2]), ("SOLD", holds[3])):
        with pytest.raises(IntegrityError, match="uq_seat_active"):
            async with engine.begin() as conn:
                await conn.execute(insert, {"h": hold, "e": event, "s": seat, "st": status, "t": NOW})


@pytest.mark.asyncio
async def test_check_de_zona_rechaza_disponibilidad_fuera_de_rango(engine):
    """
    GIVEN zone_inventory con CHECK (available >= 0 AND available <= capacity)
    WHEN se inserta available negativo o mayor que capacity
    THEN falla; un valor válido se acepta
    """
    ok = text("INSERT INTO zone_inventory (zone_id, capacity, available) VALUES (:z, :c, :a)")
    async with engine.begin() as conn:
        await conn.execute(ok, {"z": str(uuid.uuid4()), "c": 10, "a": 10})
    for capacity, available in ((10, -1), (10, 11)):
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(ok, {"z": str(uuid.uuid4()), "c": capacity, "a": available})

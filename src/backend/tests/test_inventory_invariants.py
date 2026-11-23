"""Tarea 2.1: el helper de invariantes pasa con datos válidos y falla con datos corrompidos a propósito.

Las tablas reales llegan con la migración 5.1; acá se usan tablas TEMP con las columnas de D4
(se descartan al cerrar la transacción), sembradas a mano.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from tests.inventory_invariants import assert_inventory_invariants
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

DDL = [
    "CREATE TEMP TABLE seat_allocation (hold_id uuid, event_id uuid, seat_id uuid, status text, "
    "held_until timestamptz) ON COMMIT DROP",
    "CREATE TEMP TABLE zone_inventory (zone_id uuid PRIMARY KEY, capacity int, available int) ON COMMIT DROP",
    "CREATE TEMP TABLE zone_hold (hold_id uuid, zone_id uuid, qty int, status text, "
    "held_until timestamptz) ON COMMIT DROP",
]
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


async def _seed_valid(conn):
    for ddl in DDL:
        await conn.execute(text(ddl))
    event, seat, zone = (str(uuid.uuid4()) for _ in range(3))
    await conn.execute(
        text("INSERT INTO seat_allocation VALUES (:h, :e, :s, 'HELD', :t), (:h2, :e, :s, 'EXPIRED', :t)"),
        {"h": str(uuid.uuid4()), "h2": str(uuid.uuid4()), "e": event, "s": seat, "t": NOW},
    )
    # capacity 50 = available 40 + held 6 + sold 4
    await conn.execute(text("INSERT INTO zone_inventory VALUES (:z, 50, 40)"), {"z": zone})
    await conn.execute(
        text("INSERT INTO zone_hold VALUES (:h, :z, 6, 'HELD', :t), (:h2, :z, 4, 'SOLD', :t), (:h3, :z, 9, 'EXPIRED', :t)"),
        {"h": str(uuid.uuid4()), "h2": str(uuid.uuid4()), "h3": str(uuid.uuid4()), "z": zone, "t": NOW},
    )
    return event, seat, zone


@pytest.mark.asyncio
async def test_invariantes_pasan_con_datos_validos(engine):
    """
    GIVEN inventario sembrado a mano y consistente (1 asignación activa por asiento; 50 = 40 + 6 + 4)
    WHEN se ejecuta assert_inventory_invariants
    THEN no falla (las asignaciones EXPIRED no cuentan como activas ni como held/sold)
    """
    async with engine.begin() as conn:
        await _seed_valid(conn)
        await assert_inventory_invariants(conn)


@pytest.mark.asyncio
async def test_invariantes_detectan_doble_asignacion_activa(engine):
    """
    GIVEN un asiento con dos asignaciones activas (HELD y SOLD) corrompidas a propósito
    WHEN se ejecuta assert_inventory_invariants
    THEN falla indicando el asiento duplicado
    """
    async with engine.begin() as conn:
        event, seat, _ = await _seed_valid(conn)
        await conn.execute(
            text("INSERT INTO seat_allocation VALUES (:h, :e, :s, 'SOLD', :t)"),
            {"h": str(uuid.uuid4()), "e": event, "s": seat, "t": NOW},
        )
        with pytest.raises(AssertionError, match="más de una asignación activa"):
            await assert_inventory_invariants(conn)


@pytest.mark.asyncio
async def test_invariantes_detectan_zona_descuadrada(engine):
    """
    GIVEN una zona cuyo available se corrompió (capacity 50 != 41 + 6 + 4)
    WHEN se ejecuta assert_inventory_invariants
    THEN falla indicando la zona
    """
    async with engine.begin() as conn:
        _, _, zone = await _seed_valid(conn)
        await conn.execute(text("UPDATE zone_inventory SET available = 41 WHERE zone_id = :z"), {"z": zone})
        with pytest.raises(AssertionError, match="capacity != available"):
            await assert_inventory_invariants(conn)

"""Helper de invariantes de inventario (tarea 2.1).

Mapeo asumido (D4): la `section_id` del payload de zonas es el `zone_id` de `zone_inventory`.
Las tablas se referencian sin calificar: la conexión debe tener `search_path` = esquema `ticketing`.

Invariantes:
  1. A lo sumo 1 asignación activa (HELD o SOLD) por (event_id, seat_id).
  2. Por zona: capacity = available + held + sold, con held/sold = suma de qty en `zone_hold` por estado.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

SEAT_VIOLATIONS_SQL = """
SELECT event_id, seat_id, count(*) AS active
FROM seat_allocation
WHERE status IN ('HELD', 'SOLD')
GROUP BY event_id, seat_id
HAVING count(*) > 1
"""

ZONE_VIOLATIONS_SQL = """
SELECT zi.zone_id, zi.capacity, zi.available,
       COALESCE(z.held, 0) AS held, COALESCE(z.sold, 0) AS sold
FROM zone_inventory zi
LEFT JOIN (
    SELECT zone_id,
           SUM(qty) FILTER (WHERE status = 'HELD') AS held,
           SUM(qty) FILTER (WHERE status = 'SOLD') AS sold
    FROM zone_hold
    GROUP BY zone_id
) z ON z.zone_id = zi.zone_id
WHERE zi.capacity <> zi.available + COALESCE(z.held, 0) + COALESCE(z.sold, 0)
"""


async def _check(conn: AsyncConnection) -> None:
    seats = (await conn.execute(text(SEAT_VIOLATIONS_SQL))).all()
    assert not seats, f"Asientos con más de una asignación activa: {seats}"
    zones = (await conn.execute(text(ZONE_VIOLATIONS_SQL))).all()
    assert not zones, f"Zonas con capacity != available + held + sold: {zones}"


async def assert_inventory_invariants(target: AsyncEngine | AsyncConnection) -> None:
    """Falla (AssertionError) si el inventario viola alguna invariante."""
    if isinstance(target, AsyncEngine):
        async with target.connect() as conn:
            await _check(conn)
    else:
        await _check(target)

"""Expiración de holds en SQL (D5, D12): un único camino que usan la reserva perezosa y el ciclo de expiración."""

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

UUID_ARRAY = "CAST(:ids AS uuid[])"


async def expire_holds(conn: AsyncConnection, hold_ids: Sequence[uuid.UUID]) -> None:
    """Pasa a EXPIRED los holds HELD indicados, sus asignaciones y sus zonas, y restituye el cupo una sola vez.

    Idempotente y seguro bajo concurrencia: solo actúa sobre filas todavía HELD (RETURNING), y toma los
    holds en orden de id para no provocar deadlocks entre transacciones que expiran los mismos holds.
    """
    ordered = sorted(set(hold_ids), key=str)
    if not ordered:
        return
    params = {"ids": ordered}
    await conn.execute(
        text(f"UPDATE hold SET status = 'EXPIRED', version = version + 1 WHERE hold_id = ANY({UUID_ARRAY}) AND status = 'HELD'"),
        params,
    )
    await conn.execute(
        text(f"UPDATE seat_allocation SET status = 'EXPIRED' WHERE hold_id = ANY({UUID_ARRAY}) AND status = 'HELD'"), params
    )
    restored = await conn.execute(
        text(f"UPDATE zone_hold SET status = 'EXPIRED' WHERE hold_id = ANY({UUID_ARRAY}) AND status = 'HELD' "
             "RETURNING zone_id, qty"),
        params,
    )
    per_zone: dict[uuid.UUID, int] = {}
    for zone_id, qty in restored.all():
        per_zone[zone_id] = per_zone.get(zone_id, 0) + qty
    for zone_id in sorted(per_zone, key=str):
        await conn.execute(
            text("UPDATE zone_inventory SET available = available + :qty WHERE zone_id = :z"),
            {"qty": per_zone[zone_id], "z": zone_id},
        )

"""Expiración de holds en SQL (D5, D12): un único camino que usan la reserva perezosa y el ciclo de expiración."""

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.ports import Outbox

UUID_ARRAY = "CAST(:ids AS uuid[])"


async def expire_holds(conn: AsyncConnection, hold_ids: Sequence[uuid.UUID], outbox: Outbox) -> None:
    """Expira los holds HELD indicados: hold, asignaciones y zonas pasan a EXPIRED, el cupo se restituye una sola vez y la
    orden PENDING_PAYMENT asociada pasa a EXPIRED con `ticketing.order.failed.v1` por Outbox, todo en la transacción actual.
    Es la ÚNICA implementación de la expiración: la usan la reserva perezosa de D5 y el job de D12.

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
    expired_orders = await conn.execute(
        text(
            "UPDATE orders SET status = 'EXPIRED', version = version + 1, next_payment_attempt_at = NULL "
            f"WHERE hold_id = ANY({UUID_ARRAY}) AND status = 'PENDING_PAYMENT' RETURNING order_id, hold_id"
        ),
        params,
    )
    for order_id, hold_id in sorted(expired_orders.all(), key=lambda r: str(r.order_id)):
        await outbox.add(
            "ticketing.order.failed.v1",
            str(order_id),
            {"order_id": str(order_id), "hold_id": str(hold_id), "reason": "EXPIRED", "detail": None},
        )

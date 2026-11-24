from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.ports import Clock, HoldRepository
from ticketing_app.domain.errors import StaleVersion
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.ids import HoldId, SeatId, UserId, ZoneId
from ticketing_app.infrastructure.adapters.postgres.expiration import expire_holds
from ticketing_app.infrastructure.adapters.postgres.outbox import PostgresOutbox


class PostgresHoldRepository(HoldRepository):
    """Persistencia del agregado Hold con lock optimista por `version` y mapeo manual fila <-> dominio."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._outbox = PostgresOutbox(conn, clock)

    async def add(self, hold: Hold) -> None:
        await self._conn.execute(
            text(
                "INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version, currency) "
                "VALUES (:h, :u, :e, :s, :t, :x, :v, :c)"
            ),
            {"h": hold.hold_id.value, "u": hold.user_id.value, "e": hold.event_id, "s": hold.status.value,
             "t": hold.held_until, "x": hold.extension_count, "v": hold.version, "c": hold.currency},
        )

    async def get(self, hold_id: HoldId) -> Hold | None:
        row = (
            await self._conn.execute(text("SELECT * FROM hold WHERE hold_id = :h"), {"h": hold_id.value})
        ).mappings().first()
        if row is None:
            return None
        seats = (
            await self._conn.execute(
                text("SELECT seat_id, unit_price_minor FROM seat_allocation WHERE hold_id = :h ORDER BY seat_id"),
                {"h": hold_id.value},
            )
        ).all()
        zones = (
            await self._conn.execute(
                text("SELECT zone_id, qty, unit_price_minor FROM zone_hold WHERE hold_id = :h ORDER BY zone_id"),
                {"h": hold_id.value},
            )
        ).all()
        prices = {str(r.seat_id): int(r.unit_price_minor) for r in seats if r.unit_price_minor is not None}
        prices |= {str(r.zone_id): int(r.unit_price_minor) for r in zones if r.unit_price_minor is not None}
        return Hold(
            hold_id=HoldId(row["hold_id"]),
            user_id=UserId(row["user_id"]),
            event_id=row["event_id"],
            seat_ids=tuple(SeatId(r.seat_id) for r in seats),
            zones=tuple((ZoneId(r.zone_id), r.qty) for r in zones),
            held_until=row["held_until"],
            unit_prices=prices,
            currency=(row["currency"] or "").strip(),
            status=HoldStatus(row["status"]),
            extension_count=row["extension_count"],
            version=row["version"],
        )

    async def save(self, hold: Hold, expected_version: int) -> None:
        result = await self._conn.execute(
            text(
                "UPDATE hold SET status = :s, held_until = :t, extension_count = :x, version = :v "
                "WHERE hold_id = :h AND version = :expected"
            ),
            {"s": hold.status.value, "t": hold.held_until, "x": hold.extension_count, "v": hold.version,
             "h": hold.hold_id.value, "expected": expected_version},
        )
        if result.rowcount != 1:
            raise StaleVersion()
        # Un único camino de guardado: la prórroga se propaga a las líneas todavía retenidas (D4).
        for table in ("seat_allocation", "zone_hold"):
            await self._conn.execute(
                text(f"UPDATE {table} SET held_until = :t WHERE hold_id = :h AND status = 'HELD'"),
                {"t": hold.held_until, "h": hold.hold_id.value},
            )

    async def list_due(self, now: datetime, limit: int) -> list[Hold]:
        ids = (
            await self._conn.execute(
                text("SELECT hold_id FROM hold WHERE status = 'HELD' AND held_until < :now ORDER BY held_until LIMIT :n"),
                {"now": now, "n": limit},
            )
        ).scalars().all()
        holds = [await self.get(HoldId(i)) for i in ids]
        return [h for h in holds if h is not None]


    async def expire_due(self, now: datetime, limit: int) -> list[HoldId]:
        ids = (
            await self._conn.execute(
                text(
                    "SELECT hold_id FROM hold WHERE status = 'HELD' AND held_until < :now "
                    "ORDER BY held_until LIMIT :n FOR UPDATE SKIP LOCKED"
                ),
                {"now": now, "n": limit},
            )
        ).scalars().all()
        await expire_holds(self._conn, ids, self._outbox)  # la misma expiración que la reserva perezosa
        return [HoldId(i) for i in ids]

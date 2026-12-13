import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.ports import Clock, PriceQuote, SeatInventory, ZoneInventory
from ticketing_app.domain.errors import SeatNotFound, SeatUnavailable, ZoneNotFound, ZoneSoldOut
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.ids import SeatId, ZoneId
from ticketing_app.infrastructure.adapters.postgres.expiration import expire_holds
from ticketing_app.infrastructure.adapters.postgres.outbox import PostgresOutbox

IDS = "CAST(:ids AS uuid[])"


def _single_currency(rows) -> str:
    currencies = {row.currency for row in rows}
    if len(currencies) > 1:
        raise ValueError("El inventario del pedido mezcla monedas distintas")
    return currencies.pop() if currencies else "ARS"


class PostgresSeatInventory(SeatInventory):
    """Asientos numerados: INSERT con índice único parcial uq_seat_active (D5). Sin locks explícitos."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._outbox = PostgresOutbox(conn, clock)

    async def quote(
        self, event_id: uuid.UUID, seat_ids: Sequence[SeatId], zones: Sequence[tuple[ZoneId, int]]
    ) -> PriceQuote:
        if not seat_ids:
            return PriceQuote("ARS", {})
        wanted = {s.value for s in seat_ids}
        rows = (
            await self._conn.execute(
                text(
                    "SELECT s.seat_id, sec.price_minor, sec.currency FROM seat s "
                    "JOIN inventory_section sec ON sec.section_id = s.section_id "
                    f"WHERE sec.event_id = :e AND s.seat_id = ANY({IDS})"
                ),
                {"e": event_id, "ids": list(wanted)},
            )
        ).all()
        if {r.seat_id for r in rows} != wanted:
            raise SeatNotFound()
        return PriceQuote(_single_currency(rows), {str(r.seat_id): int(r.price_minor) for r in rows})

    async def reserve(self, hold: Hold, now: datetime) -> None:
        if not hold.seat_ids:
            return
        seat_ids = sorted((s.value for s in hold.seat_ids), key=str)  # orden fijo: evita deadlocks (D5)
        # Los holds vencidos que nadie expiró se ceden: la disponibilidad evalúa held_until.
        stale = await self._conn.execute(
            text(
                "SELECT DISTINCT hold_id FROM seat_allocation WHERE event_id = :e AND status = 'HELD' "
                f"AND held_until < :now AND seat_id = ANY({IDS})"
            ),
            {"e": hold.event_id, "now": now, "ids": seat_ids},
        )
        await expire_holds(self._conn, [r.hold_id for r in stale.all()], self._outbox)
        for seat_id in seat_ids:
            try:
                async with self._conn.begin_nested():
                    await self._conn.execute(
                        text(
                            "INSERT INTO seat_allocation (hold_id, event_id, seat_id, status, held_until, unit_price_minor) "
                            "VALUES (:h, :e, :s, 'HELD', :until, :price)"
                        ),
                        {"h": hold.hold_id.value, "e": hold.event_id, "s": seat_id, "until": hold.held_until,
                         "price": hold.unit_prices[str(seat_id)]},
                    )
            except IntegrityError as error:
                if "uq_seat_active" in str(error.orig):
                    raise SeatUnavailable() from error  # el UnitOfWork revierte todo el pedido
                raise

    async def confirm(self, hold: Hold) -> None:
        await self._conn.execute(
            text("UPDATE seat_allocation SET status = 'SOLD' WHERE hold_id = :h AND status = 'HELD'"),
            {"h": hold.hold_id.value},
        )

    async def reacquire(self, hold: Hold, now: datetime) -> None:
        """Pago tardío (D10): inserta una nueva asignación SOLD por asiento. Una violación de `uq_seat_active` significa que
        otro cliente ya lo compró o lo retiene (SeatUnavailable); el llamador revierte todo con un savepoint."""
        if not hold.seat_ids:
            return
        seat_ids = sorted((s.value for s in hold.seat_ids), key=str)
        stale = await self._conn.execute(
            text(
                "SELECT DISTINCT hold_id FROM seat_allocation WHERE event_id = :e AND status = 'HELD' "
                f"AND held_until < :now AND seat_id = ANY({IDS})"
            ),
            {"e": hold.event_id, "now": now, "ids": seat_ids},
        )
        await expire_holds(self._conn, [r.hold_id for r in stale.all()], self._outbox)
        await self._conn.execute(
            text(f"DELETE FROM seat_allocation WHERE hold_id = :h AND status = 'EXPIRED' AND seat_id = ANY({IDS})"),
            {"h": hold.hold_id.value, "ids": seat_ids},
        )
        for seat_id in seat_ids:
            try:
                async with self._conn.begin_nested():
                    await self._conn.execute(
                        text(
                            "INSERT INTO seat_allocation (hold_id, event_id, seat_id, status, held_until, unit_price_minor) "
                            "VALUES (:h, :e, :s, 'SOLD', :until, :price)"
                        ),
                        {"h": hold.hold_id.value, "e": hold.event_id, "s": seat_id, "until": hold.held_until,
                         "price": hold.unit_prices[str(seat_id)]},
                    )
            except IntegrityError as error:
                if "uq_seat_active" in str(error.orig):
                    raise SeatUnavailable() from error
                raise

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        await self._conn.execute(
            text("UPDATE seat_allocation SET status = :s WHERE hold_id = :h AND status = 'HELD'"),
            {"s": final_status.value, "h": hold.hold_id.value},
        )

    async def release_sold(self, hold: Hold) -> None:
        await self._conn.execute(
            text("UPDATE seat_allocation SET status = 'RELEASED' WHERE hold_id = :h AND status = 'SOLD'"),
            {"h": hold.hold_id.value},
        )


class PostgresZoneInventory(ZoneInventory):
    """Zonas: decremento atómico condicional del cupo + zone_hold en la misma transacción (D5)."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._outbox = PostgresOutbox(conn, clock)

    async def quote(
        self, event_id: uuid.UUID, seat_ids: Sequence[SeatId], zones: Sequence[tuple[ZoneId, int]]
    ) -> PriceQuote:
        if not zones:
            return PriceQuote("ARS", {})
        wanted = {z.value for z, _ in zones}
        rows = (
            await self._conn.execute(
                text(
                    "SELECT section_id, price_minor, currency FROM inventory_section "
                    f"WHERE event_id = :e AND type = 'GENERAL' AND section_id = ANY({IDS})"
                ),
                {"e": event_id, "ids": list(wanted)},
            )
        ).all()
        if {r.section_id for r in rows} != wanted:
            raise ZoneNotFound()
        return PriceQuote(_single_currency(rows), {str(r.section_id): int(r.price_minor) for r in rows})

    async def _decrement(self, zone_id: uuid.UUID, qty: int) -> bool:
        result = await self._conn.execute(
            text("UPDATE zone_inventory SET available = available - :q WHERE zone_id = :z AND available >= :q"),
            {"q": qty, "z": zone_id},
        )
        return result.rowcount == 1

    async def reserve(self, hold: Hold, now: datetime) -> None:
        for zone, qty in sorted(hold.zones, key=lambda item: str(item[0])):  # orden fijo: sin deadlocks
            if not await self._decrement(zone.value, qty):
                # Sin cupo: se ceden los holds vencidos de esa zona que el job no procesó y se reintenta una vez.
                stale = await self._conn.execute(
                    text("SELECT DISTINCT hold_id FROM zone_hold WHERE zone_id = :z AND status = 'HELD' AND held_until < :now"),
                    {"z": zone.value, "now": now},
                )
                await expire_holds(self._conn, [r.hold_id for r in stale.all()], self._outbox)
                if not await self._decrement(zone.value, qty):
                    raise ZoneSoldOut()
            await self._conn.execute(
                text(
                    "INSERT INTO zone_hold (hold_id, zone_id, qty, status, held_until, unit_price_minor) "
                    "VALUES (:h, :z, :q, 'HELD', :until, :price)"
                ),
                {"h": hold.hold_id.value, "z": zone.value, "q": qty, "until": hold.held_until,
                 "price": hold.unit_prices[str(zone)]},
            )

    async def confirm(self, hold: Hold) -> None:
        await self._conn.execute(
            text("UPDATE zone_hold SET status = 'SOLD' WHERE hold_id = :h AND status = 'HELD'"), {"h": hold.hold_id.value}
        )

    async def reacquire(self, hold: Hold, now: datetime) -> None:
        """Pago tardío (D10): decremento atómico condicional del cupo y una nueva fila SOLD por zona."""
        for zone, qty in sorted(hold.zones, key=lambda item: str(item[0])):
            if not await self._decrement(zone.value, qty):
                stale = await self._conn.execute(
                    text("SELECT DISTINCT hold_id FROM zone_hold WHERE zone_id = :z AND status = 'HELD' AND held_until < :now"),
                    {"z": zone.value, "now": now},
                )
                await expire_holds(self._conn, [r.hold_id for r in stale.all()], self._outbox)
                if not await self._decrement(zone.value, qty):
                    raise ZoneSoldOut()
            await self._conn.execute(
                text("DELETE FROM zone_hold WHERE hold_id = :h AND zone_id = :z AND status = 'EXPIRED'"),
                {"h": hold.hold_id.value, "z": zone.value},
            )
            await self._conn.execute(
                text(
                    "INSERT INTO zone_hold (hold_id, zone_id, qty, status, held_until, unit_price_minor) "
                    "VALUES (:h, :z, :q, 'SOLD', :until, :price)"
                ),
                {"h": hold.hold_id.value, "z": zone.value, "q": qty, "until": hold.held_until,
                 "price": hold.unit_prices[str(zone)]},
            )

    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        rows = await self._conn.execute(
            text("UPDATE zone_hold SET status = :s WHERE hold_id = :h AND status = 'HELD' RETURNING zone_id, qty"),
            {"s": final_status.value, "h": hold.hold_id.value},
        )
        for zone_id, qty in sorted(rows.all(), key=lambda r: str(r.zone_id)):
            await self._conn.execute(
                text("UPDATE zone_inventory SET available = available + :q WHERE zone_id = :z"), {"q": qty, "z": zone_id}
            )

    async def release_sold(self, hold: Hold) -> None:
        rows = await self._conn.execute(
            text("UPDATE zone_hold SET status = 'RELEASED' WHERE hold_id = :h AND status = 'SOLD' RETURNING zone_id, qty"),
            {"h": hold.hold_id.value},
        )
        for zone_id, qty in sorted(rows.all(), key=lambda r: str(r.zone_id)):
            await self._conn.execute(
                text("UPDATE zone_inventory SET available = available + :q WHERE zone_id = :z"), {"q": qty, "z": zone_id}
            )

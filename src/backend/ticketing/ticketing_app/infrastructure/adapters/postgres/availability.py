import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from ticketing_app.application.ports import (
    AvailabilityReader,
    EventAvailability,
    EventSaleStatus,
    SectionAvailability,
)


class PostgresAvailabilityReader(AvailabilityReader):
    """Una consulta por modalidad sobre el esquema `ticketing` (sin JOIN con otros esquemas), en una lectura simple."""

    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def get_availability(self, event_id: uuid.UUID, now: datetime, include_seats: bool) -> EventAvailability | None:
        async with self._engine.connect() as conn:
            status = await conn.scalar(text("SELECT status FROM event_sale WHERE event_id = :e"), {"e": event_id})
            if status is None:
                return None
            cancelled = status == EventSaleStatus.CANCELLED.value

            seats = (
                await conn.execute(
                    text(
                        "SELECT sec.section_id, count(s.seat_id) AS capacity, "
                        "count(s.seat_id) FILTER (WHERE a.seat_id IS NOT NULL) AS unavailable, "
                        "COALESCE(array_agg(s.seat_id) FILTER (WHERE a.seat_id IS NOT NULL), '{}') AS seat_ids "
                        "FROM inventory_section sec JOIN seat s ON s.section_id = sec.section_id "
                        "LEFT JOIN seat_allocation a ON a.seat_id = s.seat_id AND a.event_id = sec.event_id "
                        "AND (a.status = 'SOLD' OR (a.status = 'HELD' AND a.held_until > :now)) "
                        "WHERE sec.event_id = :e AND sec.type = 'NUMBERED' GROUP BY sec.section_id"
                    ),
                    {"e": event_id, "now": now},
                )
            ).all()
            # Sección NUMBERED sin asientos proyectados: no aparece en el JOIN; se informa con capacidad 0.
            empty = (
                await conn.execute(
                    text(
                        "SELECT sec.section_id FROM inventory_section sec WHERE sec.event_id = :e AND sec.type = 'NUMBERED' "
                        "AND NOT EXISTS (SELECT 1 FROM seat s WHERE s.section_id = sec.section_id)"
                    ),
                    {"e": event_id},
                )
            ).all()
            zones = (
                await conn.execute(
                    text(
                        "SELECT sec.section_id, z.capacity, z.available + COALESCE(("
                        "SELECT SUM(h.qty) FROM zone_hold h WHERE h.zone_id = z.zone_id "
                        "AND h.status = 'HELD' AND h.held_until <= :now), 0) AS available "
                        "FROM inventory_section sec JOIN zone_inventory z ON z.zone_id = sec.section_id "
                        "WHERE sec.event_id = :e AND sec.type = 'GENERAL'"
                    ),
                    {"e": event_id, "now": now},
                )
            ).all()

        sections = [
            SectionAvailability(
                r.section_id, "NUMBERED", r.capacity, 0 if cancelled else r.capacity - r.unavailable,
                tuple(sorted(r.seat_ids, key=str)) if include_seats else None,
            )
            for r in seats
        ]
        sections += [
            SectionAvailability(r.section_id, "NUMBERED", 0, 0, () if include_seats else None) for r in empty
        ]
        sections += [
            SectionAvailability(r.section_id, "GENERAL", r.capacity, 0 if cancelled else int(r.available))
            for r in zones
        ]
        return EventAvailability(event_id, EventSaleStatus(status), tuple(sorted(sections, key=lambda s: str(s.section_id))))

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.ports import (
    CapacityChange,
    CapacityChangeStatus,
    CatalogProjection,
    Clock,
    EventSale,
    EventSaleStatus,
    ProjectedSection,
    QueueFlagStatus,
)

SEAT_BATCH_SIZE = 5000  # filas por sentencia: una sección NUMBERED admite hasta 5.000 asientos (design D3)


class PostgresCatalogProjection(CatalogProjection):
    """Proyección de Catalog en el esquema `ticketing`. Todo ocurre en la transacción del UnitOfWork (la del inbox)."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def get_event_sale(self, event_id: uuid.UUID) -> EventSale | None:
        row = (
            await self._conn.execute(
                text("SELECT status, last_event_at, requires_queue, starts_at FROM event_sale WHERE event_id = :e"),
                {"e": event_id},
            )
        ).first()
        if row is None:
            return None
        return EventSale(
            event_id,
            EventSaleStatus(row.status),
            row.last_event_at,
            requires_queue=row.requires_queue,
            starts_at=row.starts_at,
        )

    async def set_requires_queue(
        self,
        event_id: uuid.UUID,
        requires_queue: bool,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> QueueFlagStatus:
        applied = await self._conn.execute(
            text(
                "UPDATE event_sale SET requires_queue = :r, queue_event_at = :at, updated_at = :now, "
                "starts_at = COALESCE(CAST(:starts_at AS timestamptz), starts_at) "
                "WHERE event_id = :e AND (queue_event_at IS NULL OR queue_event_at < :at) RETURNING 1"
            ),
            {"e": event_id, "r": requires_queue, "at": occurred_at, "now": self._clock.now(), "starts_at": starts_at},
        )
        if applied.first() is not None:
            return QueueFlagStatus.APPLIED
        exists = await self._conn.scalar(text("SELECT 1 FROM event_sale WHERE event_id = :e"), {"e": event_id})
        return QueueFlagStatus.STALE if exists else QueueFlagStatus.NOT_PROJECTED

    async def upsert_event_sale(
        self,
        event_id: uuid.UUID,
        status: EventSaleStatus,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> bool:
        applied = await self._conn.execute(
            text(
                "INSERT INTO event_sale (event_id, status, last_event_at, updated_at, starts_at) "
                "VALUES (:e, :s, :at, :now, :starts_at) "
                "ON CONFLICT (event_id) DO UPDATE SET status = EXCLUDED.status, last_event_at = EXCLUDED.last_event_at, "
                "updated_at = EXCLUDED.updated_at, "
                "starts_at = COALESCE(EXCLUDED.starts_at, event_sale.starts_at) "
                "WHERE event_sale.last_event_at < EXCLUDED.last_event_at RETURNING 1"
            ),
            {"e": event_id, "s": status.value, "at": occurred_at, "now": self._clock.now(), "starts_at": starts_at},
        )
        return applied.first() is not None

    async def project_sections(self, event_id: uuid.UUID, sections: Sequence[ProjectedSection]) -> None:
        for section in sections:
            await self._conn.execute(
                text(
                    "INSERT INTO inventory_section (section_id, event_id, type, price_minor, currency) "
                    "VALUES (:s, :e, :t, :p, :c) ON CONFLICT (section_id) DO NOTHING"
                ),
                {"s": section.section_id, "e": event_id, "t": section.type, "p": section.price_minor,
                 "c": section.currency},
            )
            if section.type == "NUMBERED":
                await self._insert_seats(section)
            else:  # la sección GENERAL es una zona: zone_id = section_id (D4 de 03)
                await self._conn.execute(
                    text(
                        "INSERT INTO zone_inventory (zone_id, capacity, available) VALUES (:z, :c, :c) "
                        "ON CONFLICT (zone_id) DO NOTHING"
                    ),
                    {"z": section.section_id, "c": section.capacity},
                )

    async def _insert_seats(self, section: ProjectedSection) -> None:
        seats = section.seats
        for start in range(0, len(seats), SEAT_BATCH_SIZE):
            batch = seats[start : start + SEAT_BATCH_SIZE]
            await self._conn.execute(
                text(
                    "INSERT INTO seat (seat_id, section_id, row, number) "
                    "SELECT s.seat_id, :section, s.row, s.number FROM unnest("
                    "CAST(:ids AS uuid[]), CAST(:rows AS text[]), CAST(:numbers AS integer[])"
                    ") AS s(seat_id, row, number) ON CONFLICT (seat_id) DO NOTHING"
                ),
                {"section": section.section_id, "ids": [s.seat_id for s in batch],
                 "rows": [s.row for s in batch], "numbers": [s.number for s in batch]},
            )

    async def change_zone_capacity(self, zone_id: uuid.UUID, new_capacity: int, occurred_at: datetime) -> CapacityChange:
        # Una sola sentencia (D8): held + sold = capacity - available por el invariante de la zona, así que no hace
        # falta contar holds. En un UPDATE todas las expresiones leen la fila anterior.
        row = (
            await self._conn.execute(
                text(
                    "UPDATE zone_inventory SET "
                    "capacity = GREATEST(:new, capacity - available), "
                    "available = GREATEST(:new, capacity - available) - (capacity - available), "
                    "capacity_event_at = :at "
                    "WHERE zone_id = :z AND (capacity_event_at IS NULL OR capacity_event_at < :at) "
                    "RETURNING capacity, available"
                ),
                {"new": new_capacity, "z": zone_id, "at": occurred_at},
            )
        ).first()
        if row is not None:
            return CapacityChange(CapacityChangeStatus.APPLIED, row.capacity, row.available)
        exists = await self._conn.scalar(text("SELECT 1 FROM zone_inventory WHERE zone_id = :z"), {"z": zone_id})
        return CapacityChange(CapacityChangeStatus.STALE if exists else CapacityChangeStatus.NOT_PROJECTED)

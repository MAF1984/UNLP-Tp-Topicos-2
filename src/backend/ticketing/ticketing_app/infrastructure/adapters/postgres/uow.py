from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from ticketing_app.application.ports import Clock, UnitOfWork
from ticketing_app.infrastructure.adapters.postgres.catalog_projection import PostgresCatalogProjection
from ticketing_app.infrastructure.adapters.postgres.hold_repository import PostgresHoldRepository
from ticketing_app.infrastructure.adapters.postgres.idempotency import PostgresIdempotencyStore
from ticketing_app.infrastructure.adapters.postgres.inventory import PostgresSeatInventory, PostgresZoneInventory
from ticketing_app.infrastructure.adapters.postgres.orders import (
    PostgresOrderRepository,
    PostgresRefundRepository,
    PostgresTicketRepository,
)
from ticketing_app.infrastructure.adapters.postgres.outbox import PostgresInboxGuard, PostgresOutbox
from ticketing_app.infrastructure.adapters.system_clock import SystemClock


class PostgresUnitOfWork(UnitOfWork):
    """Transacción corta READ COMMITTED sobre SQLAlchemy 2 async (Core). Un UnitOfWork por operación."""

    def __init__(self, engine: AsyncEngine, clock: Clock | None = None):
        self._engine = engine
        self._clock = clock or SystemClock()
        self._conn: AsyncConnection | None = None
        self._tx: AsyncTransaction | None = None

    async def __aenter__(self) -> "PostgresUnitOfWork":
        self._conn = await self._engine.connect()
        self._tx = await self._conn.begin()
        self.holds = PostgresHoldRepository(self._conn, self._clock)
        self.orders = PostgresOrderRepository(self._conn, self._clock)
        self.refunds = PostgresRefundRepository(self._conn, self._clock)
        self.tickets = PostgresTicketRepository(self._conn)
        self.idempotency = PostgresIdempotencyStore(self._engine, conn=self._conn)
        self.outbox = PostgresOutbox(self._conn, self._clock)
        self.inbox = PostgresInboxGuard(self._conn, self._clock)
        self.catalog = PostgresCatalogProjection(self._conn, self._clock)
        self.inventory = (
            PostgresSeatInventory(self._conn, self._clock),
            PostgresZoneInventory(self._conn, self._clock),
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            await super().__aexit__(exc_type, exc, tb)
        finally:
            await self._conn.close()

    @asynccontextmanager
    async def savepoint(self):
        async with self._conn.begin_nested():  # si el bloque lanza, se revierte solo lo hecho dentro
            yield

    async def try_advisory_lock(self, key: int) -> bool:
        return bool(await self._conn.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}))

    async def commit(self) -> None:
        await self._tx.commit()

    async def rollback(self) -> None:
        await self._tx.rollback()

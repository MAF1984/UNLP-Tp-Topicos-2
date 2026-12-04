from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from payments_app.application.ports import Clock, UnitOfWork
from payments_app.infrastructure.adapters.postgres.outbox import PostgresInboxGuard, PostgresOutbox
from payments_app.infrastructure.adapters.postgres.repositories import (
    PostgresPaymentRepository,
    PostgresRefundRepository,
    PostgresWebhookEventRepository,
)
from payments_app.infrastructure.adapters.system_clock import SystemClock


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
        self.payments = PostgresPaymentRepository(self._conn, self._clock)
        self.refunds = PostgresRefundRepository(self._conn, self._clock)
        self.webhooks = PostgresWebhookEventRepository(self._conn)
        self.outbox = PostgresOutbox(self._conn, self._clock)
        self.inbox = PostgresInboxGuard(self._conn, self._clock)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            await super().__aexit__(exc_type, exc, tb)
        finally:
            await self._conn.close()

    async def commit(self) -> None:
        await self._tx.commit()

    async def rollback(self) -> None:
        await self._tx.rollback()

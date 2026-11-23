from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from app.application.ports import UnitOfWork
from app.infrastructure.adapters.postgres.hold_repository import PostgresHoldRepository
from app.infrastructure.adapters.postgres.idempotency import PostgresIdempotencyStore
from app.infrastructure.adapters.postgres.inventory import PostgresSeatInventory, PostgresZoneInventory


class _Pending:
    """Puerto todavía sin adaptador PostgreSQL: falla con claridad en lugar de un AttributeError."""

    def __init__(self, name: str, task: str):
        self._name, self._task = name, task

    def __getattr__(self, item):
        raise NotImplementedError(f"UnitOfWork.{self._name} se implementa en la tarea {self._task}")


class PostgresUnitOfWork(UnitOfWork):
    """Transacción corta READ COMMITTED sobre SQLAlchemy 2 async (Core). Un UnitOfWork por operación."""

    def __init__(self, engine: AsyncEngine):
        self._engine = engine
        self._conn: AsyncConnection | None = None
        self._tx: AsyncTransaction | None = None
        self.orders = _Pending("orders", "10.1/10.2")
        self.refunds = _Pending("refunds", "10.1")
        self.outbox = _Pending("outbox", "7.3")
        self.inbox = _Pending("inbox", "7.3")

    async def __aenter__(self) -> "PostgresUnitOfWork":
        self._conn = await self._engine.connect()
        self._tx = await self._conn.begin()
        self.holds = PostgresHoldRepository(self._conn)
        self.idempotency = PostgresIdempotencyStore(self._engine, conn=self._conn)
        self.inventory = (PostgresSeatInventory(self._conn), PostgresZoneInventory(self._conn))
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

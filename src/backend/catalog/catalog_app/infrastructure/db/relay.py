from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from catalog_app.application.ports import RelayUnitOfWorkPort
from catalog_app.infrastructure.db.repositories import PostgresOutboxRelayStore


class PostgresRelayUnitOfWork(RelayUnitOfWorkPort):
    """Sesión propia por corrida del relay (no usa `get_db_session`, que es por request): confirma al salir."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> "PostgresRelayUnitOfWork":
        self._session = self._session_factory()
        self.outbox = PostgresOutboxRelayStore(self._session)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        assert self._session is not None
        try:
            if exc_type is None:
                await self._session.commit()
            else:
                await self._session.rollback()
        finally:
            await self._session.close()

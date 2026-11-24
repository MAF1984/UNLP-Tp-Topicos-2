from collections.abc import Callable

from ticketing_app.application.ports import Clock, UnitOfWork


class IdempotencyCleanupService:
    """Borra las claves de idempotencia de más de 24 h (D6, D12). Lo invoca el ciclo de fondo de expiración."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork], clock: Clock):
        self._uow_factory = uow_factory
        self._clock = clock

    async def run_once(self) -> int:
        async with self._uow_factory() as uow:
            return await uow.idempotency.purge_expired(self._clock.now())

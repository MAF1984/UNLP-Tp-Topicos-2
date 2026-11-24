import asyncio
import logging
from collections.abc import Callable

from ticketing_app.application.idempotency_cleanup import IdempotencyCleanupService
from ticketing_app.application.ports import Clock, UnitOfWork
from ticketing_app.application.transient_errors import retry_on_conflict

logger = logging.getLogger("ticketing.expiration")

# Clave del bloqueo consultivo del job de expiración (un entero fijo: "TKEXP"): solo una instancia trabaja a la vez.
EXPIRATION_LOCK_KEY = 0x544B455850


class ExpirationService:
    """Job de expiración (D12, cada 30 s): vence los holds, libera su inventario y expira la orden asociada.

    - Una sola instancia trabaja a la vez (`pg_try_advisory_xact_lock`); las demás ven False y no hacen nada.
    - Toma los holds vencidos en lotes (FOR UPDATE SKIP LOCKED) y los expira con la MISMA implementación que usa la
      reserva perezosa de D5 (`HoldRepository.expire_due`): hold, líneas, cupo, orden PENDING_PAYMENT -> EXPIRED y
      `ticketing.order.failed.v1` por Outbox en la misma transacción.
    - El mismo ciclo borra las claves de idempotencia de más de 24 h (`IdempotencyCleanupService`, tarea 6.4).
    La corrección no depende de este job: la disponibilidad evalúa `held_until`.
    """

    def __init__(self, uow_factory: Callable[[], UnitOfWork], clock: Clock, batch_size: int = 200):
        self._uow_factory = uow_factory
        self._clock = clock
        self._batch_size = batch_size
        self._cleanup = IdempotencyCleanupService(uow_factory, clock)

    async def run_once(self) -> int:

        async def expire() -> list:
            async with self._uow_factory() as uow:
                if not await uow.try_advisory_lock(EXPIRATION_LOCK_KEY):
                    return []
                return await uow.holds.expire_due(self._clock.now(), self._batch_size)

        expired = await retry_on_conflict(expire)  # un deadlock con una confirmación de pago se reintenta en el momento
        purged = await self._cleanup.run_once()
        if expired or purged:
            logger.info("Expiración: %s holds vencidos, %s claves de idempotencia purgadas", len(expired), purged)
        return len(expired)

    async def run_forever(self, stop: asyncio.Event, interval: float = 30.0) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria
                logger.exception("Falló una corrida del job de expiración")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass

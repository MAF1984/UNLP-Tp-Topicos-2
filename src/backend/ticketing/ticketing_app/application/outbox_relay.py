import asyncio
import logging
from collections.abc import Callable

from ticketing_app.application.ports import Clock, EventPublisher, UnitOfWork

logger = logging.getLogger("ticketing.outbox")


class OutboxRelay:
    """Relay de polling del Outbox (D9): publica los eventos pendientes y los marca como publicados.

    Cada corrida usa una transacción que mantiene bloqueadas las filas reclamadas (FOR UPDATE SKIP LOCKED), de modo
    que dos relays en paralelo nunca publican el mismo evento. La entrega es at-least-once: si el proceso muere entre
    publicar y confirmar, el evento se publica de nuevo y los consumidores lo deduplican con el inbox.
    """

    def __init__(self, uow_factory: Callable[[], UnitOfWork], publisher: EventPublisher, clock: Clock):
        self._uow_factory = uow_factory
        self._publisher = publisher
        self._clock = clock

    async def run_once(self, batch_size: int = 100) -> int:
        published = 0
        async with self._uow_factory() as uow:
            for message in await uow.outbox.claim_pending(batch_size):
                try:
                    await self._publisher.publish(message)
                except Exception as error:  # noqa: BLE001 - cualquier falla del broker deja el evento pendiente
                    logger.warning("No se pudo publicar %s (%s): %r", message.message_id, message.type, error)
                    await uow.outbox.record_failure(message.message_id, repr(error))
                    break  # se conserva el orden: lo que sigue espera a la próxima corrida
                await uow.outbox.mark_published(message.message_id, self._clock.now())
                published += 1
        return published

    async def run_forever(self, stop: asyncio.Event, interval: float = 1.0, batch_size: int = 100) -> None:
        while not stop.is_set():
            try:
                await self.run_once(batch_size)
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria de la base
                logger.exception("Falló una corrida del relay del Outbox")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass

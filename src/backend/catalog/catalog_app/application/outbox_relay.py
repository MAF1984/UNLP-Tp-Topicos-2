import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from catalog_app.application.event_naming import event_version
from catalog_app.application.ports import (
    EventPublisherPort,
    OutboxMessage,
    RelayUnitOfWorkPort,
    UnroutableEventError,
)

logger = logging.getLogger("catalog.outbox")


class OutboxRelay:
    """Relay de polling de `catalog.outbox`: publica las filas pendientes en orden y las marca como publicadas.

    Cada corrida usa una transacción que mantiene bloqueadas las filas reclamadas (FOR UPDATE SKIP LOCKED), así dos
    relays en paralelo nunca publican la misma fila. La entrega es at-least-once: si el proceso muere entre publicar
    y marcar, la fila se publica de nuevo con el mismo `message_id` y los consumidores la deduplican. Ante la primera
    falla (incluido un mensaje no ruteable, D14) registra el intento y corta la corrida para conservar el orden.
    """

    def __init__(self, uow_factory: Callable[[], RelayUnitOfWorkPort], publisher: EventPublisherPort):
        self._uow_factory = uow_factory
        self._publisher = publisher

    async def run_once(self, batch_size: int = 100) -> int:
        published = 0
        async with self._uow_factory() as uow:
            for pending in await uow.outbox.claim_pending(batch_size):
                message = OutboxMessage(
                    message_id=pending.message_id,
                    type=pending.event_type,
                    version=event_version(pending.event_type),
                    aggregate_id=pending.aggregate_id,
                    occurred_at=pending.created_at,
                    trace_id=pending.trace_id or uuid4().hex,
                    payload=pending.payload,
                )
                try:
                    await self._publisher.publish(message)
                except UnroutableEventError:
                    logger.warning(
                        "Mensaje no ruteable, queda pendiente: %s (%s)", message.message_id, message.type
                    )
                    await uow.outbox.record_failure(message.message_id, f"UNROUTABLE: {message.type}")
                    break
                except Exception as error:  # noqa: BLE001 - cualquier falla del broker deja la fila pendiente
                    logger.warning("No se pudo publicar %s (%s): %r", message.message_id, message.type, error)
                    await uow.outbox.record_failure(message.message_id, repr(error))
                    break
                await uow.outbox.mark_published(message.message_id, datetime.now(UTC))
                published += 1
        return published

    async def run_forever(self, stop: asyncio.Event, interval: float = 1.0, batch_size: int = 100) -> None:
        while not stop.is_set():
            try:
                await self.run_once(batch_size)
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria de la base
                logger.exception("Falló una corrida del relay del outbox de Catalog")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass

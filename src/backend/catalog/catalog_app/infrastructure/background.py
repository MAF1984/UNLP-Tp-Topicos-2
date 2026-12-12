"""Tareas de fondo de Catalog: relay del outbox a RabbitMQ. Se activan con CATALOG_BACKGROUND_ENABLED=true.

Si RabbitMQ no está disponible el servicio sigue atendiendo HTTP: el outbox es transaccional, las filas quedan
pendientes y la conexión se reintenta cada RECONNECT_DELAY_S sin terminar el proceso (design D11)."""

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable

import aio_pika

from catalog_app.application.outbox_relay import OutboxRelay
from catalog_app.application.ports import RelayUnitOfWorkPort
from catalog_app.infrastructure.messaging.rabbitmq_publisher import RabbitMQPublisher
from catalog_app.infrastructure.messaging.rabbitmq_topology import DEFAULT_EXCHANGE, declare_exchange

logger = logging.getLogger("catalog.background")

RECONNECT_DELAY_S = 5.0


def amqp_url() -> str:
    return (
        f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
        f"@{os.getenv('RABBITMQ_HOST', 'localhost')}:{os.getenv('RABBITMQ_PORT', '5672')}/"
    )


def background_enabled() -> bool:
    return os.getenv("CATALOG_BACKGROUND_ENABLED", "false").lower() == "true"


class BackgroundTasks:
    """Supervisa el relay: reconecta con RabbitMQ sin tumbar el servicio."""

    def __init__(self, uow_factory: Callable[[], RelayUnitOfWorkPort]):
        self._uow_factory = uow_factory
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._supervise())

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait_for(self._task, timeout=10)

    async def _supervise(self) -> None:
        while not self._stop.is_set():
            try:
                connection = await aio_pika.connect_robust(amqp_url())
                async with connection:
                    # on_return_raises: sin él aio-pika ignora el basic.return y un mensaje no ruteable (D14)
                    # se marcaría como publicado.
                    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                    exchange = os.getenv("EVENTS_EXCHANGE", DEFAULT_EXCHANGE)
                    await declare_exchange(channel, exchange)
                    relay = OutboxRelay(self._uow_factory, RabbitMQPublisher(channel, exchange))
                    logger.info("Catalog: relay del outbox activo (%s)", exchange)
                    await relay.run_forever(
                        self._stop, interval=float(os.getenv("OUTBOX_RELAY_INTERVAL_S", "1"))
                    )
            except Exception:  # noqa: BLE001 - se reintenta la conexión
                logger.exception("Relay del outbox sin conexión a RabbitMQ; reintento en %ss", RECONNECT_DELAY_S)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=RECONNECT_DELAY_S)

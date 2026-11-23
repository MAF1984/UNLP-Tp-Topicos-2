"""Tareas de fondo del servicio: relay del Outbox hacia RabbitMQ (D9). Se activa con OUTBOX_RELAY_ENABLED=true."""

import asyncio
import contextlib
import logging
import os

import aio_pika

from app.application.outbox_relay import OutboxRelay
from app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher
from app.infrastructure.adapters.rabbitmq_topology import DEFAULT_EXCHANGE, TICKETING_CONSUMERS, declare_topology

logger = logging.getLogger("ticketing.background")


def amqp_url() -> str:
    return (
        f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
        f"@{os.getenv('RABBITMQ_HOST', 'localhost')}:{os.getenv('RABBITMQ_PORT', '5672')}/"
    )


def relay_enabled() -> bool:
    return os.getenv("OUTBOX_RELAY_ENABLED", "false").lower() == "true"


class BackgroundTasks:
    """Supervisa el relay: si RabbitMQ no está disponible reintenta la conexión sin tumbar el servicio."""

    def __init__(self, uow_factory, clock):
        self._uow_factory = uow_factory
        self._clock = clock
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
                    channel = await connection.channel(publisher_confirms=True)
                    exchange = os.getenv("EVENTS_EXCHANGE", DEFAULT_EXCHANGE)
                    await declare_topology(channel, exchange, TICKETING_CONSUMERS)
                    relay = OutboxRelay(self._uow_factory, RabbitMQPublisher(channel, exchange), self._clock)
                    logger.info("Relay del Outbox activo (exchange %s)", exchange)
                    await relay.run_forever(self._stop, interval=float(os.getenv("OUTBOX_RELAY_INTERVAL_S", "1")))
            except Exception:  # noqa: BLE001 - se reintenta la conexión
                logger.exception("Relay del Outbox sin conexión a RabbitMQ; reintento en 5 s")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=5)

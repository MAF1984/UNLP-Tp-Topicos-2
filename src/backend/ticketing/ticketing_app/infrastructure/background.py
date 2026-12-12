"""Tareas de fondo de Ticketing (D7, D9, D10, D12): relay del Outbox, reintento acotado del pago, job de expiración y
consumidores de los eventos de Payments y de Catalog. Se activan con TICKETING_BACKGROUND_ENABLED=true (alias heredado:
OUTBOX_RELAY_ENABLED)."""

import asyncio
import contextlib
import logging
import os

import aio_pika

from ticketing_app.application.catalog_events_handler import CONSUMER as CATALOG_CONSUMER
from ticketing_app.application.event_consumer import RetryPolicy
from ticketing_app.application.outbox_relay import OutboxRelay
from ticketing_app.application.payment_events_handler import CONSUMER as PAYMENTS_CONSUMER
from ticketing_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
from ticketing_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher
from ticketing_app.infrastructure.adapters.rabbitmq_topology import (
    DEFAULT_EXCHANGE,
    TICKETING_CONSUMERS,
    declare_topology,
)

logger = logging.getLogger("ticketing.background")


def amqp_url() -> str:
    return (
        f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
        f"@{os.getenv('RABBITMQ_HOST', 'localhost')}:{os.getenv('RABBITMQ_PORT', '5672')}/"
    )


def background_enabled() -> bool:
    flag = os.getenv("TICKETING_BACKGROUND_ENABLED") or os.getenv("OUTBOX_RELAY_ENABLED", "false")
    return flag.lower() == "true"


class BackgroundTasks:
    """Supervisa las tareas de fondo: si RabbitMQ no está disponible reintenta la conexión sin tumbar el servicio."""

    def __init__(self, uow_factory, clock, retry_service, expiration_service, events_handler, catalog_handler):
        self._uow_factory = uow_factory
        self._clock = clock
        self._retry = retry_service
        self._expiration = expiration_service
        self._events = events_handler
        self._catalog = catalog_handler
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
                    handlers = {  # inbox del consumidor -> handler
                        PAYMENTS_CONSUMER: self._events.handle,
                        CATALOG_CONSUMER: self._catalog.handle,
                    }
                    consumers = []
                    for spec in TICKETING_CONSUMERS:
                        consumer = RabbitMQConsumer(
                            channel, spec, spec.inbox, self._uow_factory, handlers[spec.inbox], RetryPolicy()
                        )
                        await consumer.start()
                        consumers.append(consumer)
                    relay = OutboxRelay(self._uow_factory, RabbitMQPublisher(channel, exchange), self._clock)
                    logger.info("Ticketing: relay, reintento de pagos, expiración y consumidor activos (%s)", exchange)
                    await asyncio.gather(
                        relay.run_forever(self._stop, interval=float(os.getenv("OUTBOX_RELAY_INTERVAL_S", "1"))),
                        self._retry.run_forever(self._stop, interval=float(os.getenv("PAYMENT_RETRY_INTERVAL_S", "1"))),
                        self._expiration.run_forever(
                            self._stop, interval=float(os.getenv("EXPIRATION_INTERVAL_S", "30"))
                        ),
                    )
                    for consumer in consumers:
                        await consumer.stop()
            except Exception:  # noqa: BLE001 - se reintenta la conexión
                logger.exception("Relay del Outbox sin conexión a RabbitMQ; reintento en 5 s")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=5)

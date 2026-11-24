"""Tareas de fondo de Payments (D9, D10, D11): relay del Outbox, resolución de pagos UNKNOWN, consumidor de
reembolsos y reintento de reembolsos PENDING.

Se activan con PAYMENTS_BACKGROUND_ENABLED=true. Si RabbitMQ no está disponible, se reintenta la conexión
sin tumbar el servicio.
"""

import asyncio
import contextlib
import logging
import os

import aio_pika

from payments_app.application.event_consumer import RetryPolicy
from payments_app.application.outbox_relay import OutboxRelay
from payments_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
from payments_app.infrastructure.adapters.rabbitmq_publisher import RabbitMQPublisher
from payments_app.infrastructure.adapters.rabbitmq_topology import (
    DEFAULT_EXCHANGE,
    PAYMENTS_CONSUMERS,
    declare_topology,
)

logger = logging.getLogger("payments.background")


def amqp_url() -> str:
    return (
        f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}"
        f"@{os.getenv('RABBITMQ_HOST', 'localhost')}:{os.getenv('RABBITMQ_PORT', '5672')}/"
    )


def background_enabled() -> bool:
    return os.getenv("PAYMENTS_BACKGROUND_ENABLED", "false").lower() == "true"


class BackgroundTasks:
    def __init__(self, uow_factory, clock, resolver, refund_service):
        self._uow_factory = uow_factory
        self._clock = clock
        self._resolver = resolver
        self._refunds = refund_service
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
                    await declare_topology(channel, exchange, PAYMENTS_CONSUMERS)
                    consumer = RabbitMQConsumer(
                        channel,
                        PAYMENTS_CONSUMERS[0],
                        "payments",
                        self._refunds.process,
                        RetryPolicy(),
                    )
                    await consumer.start()
                    relay = OutboxRelay(self._uow_factory, RabbitMQPublisher(channel, exchange), self._clock)
                    logger.info("Payments: relay, resolución de UNKNOWN, consumidor y reintento de reembolsos activos")
                    await asyncio.gather(
                        relay.run_forever(self._stop, interval=float(os.getenv("OUTBOX_RELAY_INTERVAL_S", "1"))),
                        self._resolver.run_forever(
                            self._stop, interval=float(os.getenv("UNKNOWN_RESOLVER_INTERVAL_S", "10"))
                        ),
                        self._refunds.run_forever(
                            self._stop, interval=float(os.getenv("REFUND_RESOLVER_INTERVAL_S", "10"))
                        ),
                    )
                    await consumer.stop()
            except Exception:  # noqa: BLE001 - se reintenta la conexión
                logger.exception("Payments sin conexión a RabbitMQ; reintento en 5 s")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=5)

"""Arranque de los consumidores en segundo plano: el servicio levanta sin RabbitMQ y se conecta cuando aparece."""

import asyncio
import contextlib
import logging

import aio_pika

from waiting_room_app.application.event_handlers import CatalogEventsHandler, OrderEventsHandler
from waiting_room_app.infrastructure.messaging.rabbitmq_consumer import RabbitMQConsumer
from waiting_room_app.infrastructure.messaging.rabbitmq_topology import (
    CATALOG_EVENTS_SPEC,
    DEFAULT_EXCHANGE,
    TICKETING_EVENTS_SPEC,
    ConsumerSpec,
    declare_topology,
)

logger = logging.getLogger("waiting_room.messaging")


class MessagingWorkers:
    def __init__(
        self,
        amqp_url: str,
        catalog_handler: CatalogEventsHandler,
        order_handler: OrderEventsHandler,
        *,
        retry_s: float = 5.0,
        exchange: str = DEFAULT_EXCHANGE,
        catalog_spec: ConsumerSpec = CATALOG_EVENTS_SPEC,
        order_spec: ConsumerSpec = TICKETING_EVENTS_SPEC,
    ) -> None:
        self._amqp_url = amqp_url
        self._exchange, self._catalog_spec, self._order_spec = exchange, catalog_spec, order_spec
        self._catalog = catalog_handler
        self._orders = order_handler
        self._retry_s = retry_s
        self._task: asyncio.Task | None = None
        self._connection: aio_pika.abc.AbstractRobustConnection | None = None
        self._consumers: list[RabbitMQConsumer] = []

    async def _on_catalog(self, message: dict) -> None:
        await self._catalog.handle(message)

    async def _on_order(self, message: dict) -> None:
        await self._orders.handle(message)

    async def _connect(self) -> None:
        while True:
            try:
                self._connection = await aio_pika.connect_robust(self._amqp_url)
                channel = await self._connection.channel()
                await declare_topology(channel, self._exchange, [self._catalog_spec, self._order_spec])
                self._consumers = [
                    RabbitMQConsumer(channel, self._catalog_spec, self._on_catalog),
                    RabbitMQConsumer(channel, self._order_spec, self._on_order),
                ]
                for consumer in self._consumers:
                    await consumer.start()
                logger.info("waiting-room consumers started")
                return
            except Exception as error:  # noqa: BLE001 - se reintenta hasta que el broker responda
                logger.warning("RabbitMQ no disponible (%r); reintento en %.0f s", error, self._retry_s)
                await asyncio.sleep(self._retry_s)

    def start(self) -> None:
        self._task = asyncio.create_task(self._connect(), name="waiting-room-consumers")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        for consumer in self._consumers:
            with contextlib.suppress(Exception):
                await consumer.stop()
        if self._connection is not None:
            with contextlib.suppress(Exception):
                await self._connection.close()

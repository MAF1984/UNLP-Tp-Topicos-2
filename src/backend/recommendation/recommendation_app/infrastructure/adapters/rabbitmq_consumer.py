"""Consumidor RabbitMQ de ticketera.events para alimentar la proyección local reco."""

import json
import logging

import aio_pika
from aio_pika.abc import AbstractIncomingMessage

from recommendation_app.application.ingestion_service import IngestionService

logger = logging.getLogger(__name__)

EXCHANGE_NAME = "ticketera.events"
QUEUE_NAME = "recommendation.events"
BINDING_KEYS = (
    "catalog.event.published.v1",
    "catalog.event.updated.v1",
    "catalog.event.cancelled.v1",
    "ticketing.order.paid.v1",
)


class RabbitMQConsumer:
    def __init__(self, amqp_url: str, ingestion_service: IngestionService) -> None:
        self._amqp_url = amqp_url
        self._ingestion = ingestion_service
        self._connection: aio_pika.abc.AbstractRobustConnection | None = None

    async def start(self) -> None:
        self._connection = await aio_pika.connect_robust(self._amqp_url)
        channel = await self._connection.channel()
        await channel.set_qos(prefetch_count=20)
        exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
        queue = await channel.declare_queue(QUEUE_NAME, durable=True)
        for key in BINDING_KEYS:
            await queue.bind(exchange, routing_key=key)
        await queue.consume(self._on_message)
        logger.info("Recommendation RabbitMQConsumer suscripto a %s (%s)", EXCHANGE_NAME, ", ".join(BINDING_KEYS))

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        async with message.process(requeue=True):
            envelope = json.loads(message.body.decode("utf-8"))
            if "type" not in envelope and message.routing_key:
                envelope["type"] = message.routing_key
            await self._ingestion.handle_envelope(envelope)

    async def stop(self) -> None:
        if self._connection is not None and not self._connection.is_closed:
            await self._connection.close()
            self._connection = None

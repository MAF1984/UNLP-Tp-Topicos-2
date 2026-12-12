"""Topología de Catalog en RabbitMQ: solo declara el exchange topic durable compartido (idempotente).

Catalog es productor: las colas y los bindings los declaran los consumidores (Ticketing, Recommendation)."""

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange

DEFAULT_EXCHANGE = "ticketera.events"


async def declare_exchange(channel: AbstractChannel, exchange_name: str = DEFAULT_EXCHANGE) -> AbstractExchange:
    return await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)

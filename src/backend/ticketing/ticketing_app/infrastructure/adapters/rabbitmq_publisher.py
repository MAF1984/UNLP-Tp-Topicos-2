import json

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange

from ticketing_app.application.ports import EventPublisher, OutboxMessage


class RabbitMQPublisher(EventPublisher):
    """Publica en el exchange topic con publisher confirms: `publish` solo retorna cuando el broker confirmó.

    El canal debe abrirse con `publisher_confirms=True`. La routing key es el nombre del evento. No es `mandatory`:
    un evento sin consumidores enlazados todavía no es un error (pub/sub).
    """

    def __init__(self, channel: AbstractChannel, exchange_name: str, timeout: float = 10.0):
        self._channel = channel
        self._exchange_name = exchange_name
        self._timeout = timeout
        self._exchange: AbstractExchange | None = None

    async def publish(self, message: OutboxMessage) -> None:
        if self._exchange is None:
            self._exchange = await self._channel.declare_exchange(
                self._exchange_name, aio_pika.ExchangeType.TOPIC, durable=True
            )
        await self._exchange.publish(
            aio_pika.Message(
                body=json.dumps(message.to_envelope()).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=message.message_id,
                type=message.type,
                headers={"x-trace-id": message.trace_id},
            ),
            routing_key=message.type,
            timeout=self._timeout,
        )

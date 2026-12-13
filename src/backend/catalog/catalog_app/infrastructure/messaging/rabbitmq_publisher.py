import json
import logging

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange
from aiormq.exceptions import DeliveryError

from catalog_app.application.ports import (
    EventPublisherPort,
    EventPublishError,
    OutboxMessage,
    UnroutableEventError,
)
from catalog_app.infrastructure.messaging.rabbitmq_topology import declare_exchange

logger = logging.getLogger("catalog.outbox")

LARGE_PAYLOAD_BYTES = 1024 * 1024  # design D3: por encima de 1 MiB se registra un WARNING


class RabbitMQPublisher(EventPublisherPort):
    """Publica en el exchange topic con publisher confirms y `mandatory=True` (design D14).

    El canal debe abrirse con `publisher_confirms=True, on_return_raises=True`: sin lo segundo aio-pika descarta el
    `basic.return` y el mensaje no ruteable pasaría por publicado. Si el broker devuelve el mensaje porque ninguna
    cola está enlazada a la routing key, levanta `UnroutableEventError`: el relay no lo marca como publicado.
    """

    def __init__(self, channel: AbstractChannel, exchange_name: str, timeout: float = 10.0):
        self._channel = channel
        self._exchange_name = exchange_name
        self._timeout = timeout
        self._exchange: AbstractExchange | None = None

    async def publish(self, message: OutboxMessage) -> None:
        if self._exchange is None:
            self._exchange = await declare_exchange(self._channel, self._exchange_name)
        body = json.dumps(message.to_envelope(), separators=(",", ":")).encode()
        if len(body) > LARGE_PAYLOAD_BYTES:
            logger.warning("Payload grande: %s (%s) pesa %d bytes", message.message_id, message.type, len(body))
        try:
            await self._exchange.publish(
                aio_pika.Message(
                    body=body,
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    message_id=message.message_id,
                    type=message.type,
                    headers={"x-trace-id": message.trace_id},
                ),
                routing_key=message.type,
                mandatory=True,
                timeout=self._timeout,
            )
        except DeliveryError as error:
            raise UnroutableEventError(f"UNROUTABLE: {message.type} ({error})") from error
        except Exception as error:
            raise EventPublishError(repr(error)) from error

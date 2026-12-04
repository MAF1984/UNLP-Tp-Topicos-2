import json
import logging
import random
from collections.abc import Callable

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue

from ticketing_app.application.event_consumer import Handler, RetryPolicy, process_event_retrying
from ticketing_app.application.ports import UnitOfWork
from ticketing_app.infrastructure.adapters.rabbitmq_topology import QUORUM, ConsumerSpec, dlq_name, wait_queue_name

logger = logging.getLogger("ticketing.consumer")


class RabbitMQConsumer:
    """Consumidor con entrega at-least-once, inbox idempotente, reintento con backoff y DLQ (D9).

    Cada mensaje se confirma (ack) solo después de haber sido procesado, derivado a una cola de espera o enviado a la
    DLQ, y esos reenvíos usan publisher confirms: nunca se pierde un mensaje entre la cola original y el destino.
    """

    def __init__(
        self,
        channel: AbstractChannel,
        spec: ConsumerSpec,
        consumer_name: str,
        uow_factory: Callable[[], UnitOfWork],
        handler: Handler,
        policy: RetryPolicy | None = None,
    ):
        self._channel = channel
        self._spec = spec
        self._name = consumer_name
        self._uow_factory = uow_factory
        self._handler = handler
        self._policy = policy or RetryPolicy(base_delay_s=spec.base_delay_s, max_attempts=spec.max_attempts)
        self._queue: AbstractQueue | None = None
        self._tag: str | None = None

    async def start(self) -> None:
        await self._channel.set_qos(prefetch_count=10)
        self._queue = await self._channel.declare_queue(self._spec.queue, durable=True, arguments=QUORUM)
        self._tag = await self._queue.consume(self._handle)

    async def stop(self) -> None:
        if self._queue is not None and self._tag is not None:
            await self._queue.cancel(self._tag)

    async def _handle(self, incoming: AbstractIncomingMessage) -> None:
        envelope = json.loads(incoming.body)
        attempt = int((incoming.headers or {}).get("x-attempt", 0)) + 1  # número de esta entrega
        try:
            await process_event_retrying(self._uow_factory, envelope, self._name, self._handler)
        except Exception as error:  # noqa: BLE001 - cualquier falla del handler se reintenta o va a la DLQ
            await self._on_failure(incoming, attempt, error)
        await incoming.ack()

    async def _on_failure(self, incoming: AbstractIncomingMessage, attempt: int, error: Exception) -> None:
        headers = {**(incoming.headers or {}), "x-attempt": attempt, "x-error": repr(error)[:500]}
        if self._policy.should_dead_letter(attempt):
            logger.error(
                "ALERTA DLQ: %s agotó %s intentos en %s: %r", incoming.message_id, attempt, self._spec.queue, error
            )
            routing_key, expiration = dlq_name(self._spec.queue), None
        else:
            routing_key = wait_queue_name(self._spec.queue, attempt)
            expiration = self._policy.delay_s(attempt, random.Random())
        await self._channel.default_exchange.publish(
            aio_pika.Message(
                body=incoming.body,
                content_type=incoming.content_type,
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=incoming.message_id,
                type=incoming.type,
                headers=headers,
                expiration=expiration,
            ),
            routing_key=routing_key,
        )

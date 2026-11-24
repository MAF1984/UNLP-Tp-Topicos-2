import json
import logging
import random
from collections.abc import Awaitable, Callable

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue

from payments_app.application.event_consumer import RetryPolicy
from payments_app.infrastructure.adapters.rabbitmq_topology import QUORUM, ConsumerSpec, dlq_name, wait_queue_name

logger = logging.getLogger("payments.consumer")


class RabbitMQConsumer:
    """Consumidor con entrega at-least-once, reintento con backoff y DLQ (D9).

    `process(envelope)` implementa el caso de uso completo, incluida la deduplicación por inbox y sus transacciones
    (en Payments el reembolso usa tres pasos y no cabe en una única transacción).

    Cada mensaje se confirma (ack) solo después de haber sido procesado, derivado a una cola de espera o enviado a la
    DLQ, y esos reenvíos usan publisher confirms: nunca se pierde un mensaje entre la cola original y el destino.
    """

    def __init__(
        self,
        channel: AbstractChannel,
        spec: ConsumerSpec,
        consumer_name: str,
        process: Callable[[dict], Awaitable[object]],
        policy: RetryPolicy | None = None,
    ):
        self._channel = channel
        self._spec = spec
        self._name = consumer_name
        self._process = process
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
            await self._process(envelope)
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

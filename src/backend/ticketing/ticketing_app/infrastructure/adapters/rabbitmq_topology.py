"""Topología de RabbitMQ (D9): exchange topic, colas quorum por consumidor, esperas por intento y DLQ.

    ticketera.events (topic) --routing key = nombre del evento--> <cola> (quorum)
    <cola> --falla n--> <cola>.wait.<n> (clásica, TTL por mensaje = backoff con jitter) --DLX--> <cola>
    <cola> --falla 5--> <cola>.dlq (quorum, con alerta en el log)

Las colas de espera son clásicas porque RabbitMQ 3.x no admite TTL por mensaje en colas quorum; hay una por intento
para que el TTL de cada una sea casi uniforme y un mensaje no quede detrás de otro más lento.
"""

from dataclasses import dataclass, field

import aio_pika
from aio_pika.abc import AbstractChannel

DEFAULT_EXCHANGE = "ticketera.events"
QUORUM = {"x-queue-type": "quorum"}


@dataclass(frozen=True)
class ConsumerSpec:
    queue: str
    bindings: list[str]
    base_delay_s: float = 1.0
    max_attempts: int = 5


# Colas que consume Ticketing (D9). Los handlers se agregan en las tareas 10.x.
TICKETING_CONSUMERS = [
    ConsumerSpec(
        queue="ticketing.payments-events",
        bindings=["payments.payment.#", "payments.refund.completed.v1", "payments.refund.failed.v1"],
    )
]


def wait_queue_name(queue: str, attempt: int) -> str:
    return f"{queue}.wait.{attempt}"


def dlq_name(queue: str) -> str:
    return f"{queue}.dlq"


@dataclass
class Topology:
    exchange: str
    queues: dict[str, list[str]] = field(default_factory=dict)

    def all_queue_names(self) -> list[str]:
        return [name for names in self.queues.values() for name in names]


async def declare_topology(channel: AbstractChannel, exchange_name: str, specs: list[ConsumerSpec]) -> Topology:
    """Declara exchange, colas y bindings. Es idempotente: se puede ejecutar en cada arranque."""
    exchange = await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)
    topology = Topology(exchange=exchange_name)
    for spec in specs:
        main = await channel.declare_queue(spec.queue, durable=True, arguments=QUORUM)
        for routing_key in spec.bindings:
            await main.bind(exchange, routing_key=routing_key)
        names = [spec.queue]
        for attempt in range(1, spec.max_attempts):
            name = wait_queue_name(spec.queue, attempt)
            await channel.declare_queue(
                name, durable=True,
                arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": spec.queue},
            )
            names.append(name)
        await channel.declare_queue(dlq_name(spec.queue), durable=True, arguments=QUORUM)
        names.append(dlq_name(spec.queue))
        topology.queues[spec.queue] = names
    return topology

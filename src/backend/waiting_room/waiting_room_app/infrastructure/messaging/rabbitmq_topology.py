"""Topología del Waiting Room en RabbitMQ: dos colas quorum con esperas por intento y DLQ (mismo patrón que Catalog).

    ticketera.events (topic) --catalog.event.#--> waiting-room.catalog-events (quorum)
    ticketera.events (topic) --ticketing.order.paid.v1 / failed.v1--> waiting-room.ticketing-events (quorum)
    <cola> --falla n--> <cola>.wait.<n> (clásica, TTL por mensaje = backoff con jitter) --DLX--> <cola>
    <cola> --falla 5--> <cola>.dlq (quorum, con alerta en el log)
"""

from dataclasses import dataclass, field

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange

DEFAULT_EXCHANGE = "ticketera.events"
QUORUM = {"x-queue-type": "quorum"}


@dataclass(frozen=True)
class ConsumerSpec:
    queue: str
    bindings: list[str]
    base_delay_s: float = 1.0
    max_attempts: int = 5


# Catalog: published, updated y cancelled (proyectan `requires_queue` y el estado). Las capacity_changed no hacen falta.
CATALOG_EVENTS_SPEC = ConsumerSpec(queue="waiting-room.catalog-events", bindings=["catalog.event.#"])
# Ticketing: el pago o el fallo de una orden libera el cupo de checkout del comprador.
TICKETING_EVENTS_SPEC = ConsumerSpec(
    queue="waiting-room.ticketing-events", bindings=["ticketing.order.paid.v1", "ticketing.order.failed.v1"]
)
ALL_SPECS = [CATALOG_EVENTS_SPEC, TICKETING_EVENTS_SPEC]


def wait_queue_name(queue: str, attempt: int) -> str:
    return f"{queue}.wait.{attempt}"


def dlq_name(queue: str) -> str:
    return f"{queue}.dlq"


async def declare_exchange(channel: AbstractChannel, exchange_name: str = DEFAULT_EXCHANGE) -> AbstractExchange:
    return await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)


@dataclass
class Topology:
    exchange: str
    queues: dict[str, list[str]] = field(default_factory=dict)

    def all_queue_names(self) -> list[str]:
        return [name for names in self.queues.values() for name in names]


async def declare_topology(channel: AbstractChannel, exchange_name: str, specs: list[ConsumerSpec]) -> Topology:
    """Declara exchange, colas y bindings. Es idempotente: se puede ejecutar en cada arranque."""
    exchange = await declare_exchange(channel, exchange_name)
    topology = Topology(exchange=exchange_name)
    for spec in specs:
        main = await channel.declare_queue(spec.queue, durable=True, arguments=QUORUM)
        for routing_key in spec.bindings:
            await main.bind(exchange, routing_key=routing_key)
        names = [spec.queue]
        for attempt in range(1, spec.max_attempts):
            name = wait_queue_name(spec.queue, attempt)
            await channel.declare_queue(
                name,
                durable=True,
                arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": spec.queue},
            )
            names.append(name)
        await channel.declare_queue(dlq_name(spec.queue), durable=True, arguments=QUORUM)
        names.append(dlq_name(spec.queue))
        topology.queues[spec.queue] = names
    return topology

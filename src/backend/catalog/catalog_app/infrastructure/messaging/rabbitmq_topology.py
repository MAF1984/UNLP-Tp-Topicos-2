"""Topología de Catalog en RabbitMQ: exchange compartido y la cola de invalidación de la caché.

Catalog es productor del exchange `ticketera.events` (las colas de los demás consumidores las declaran ellos) y
consume sus propios eventos para invalidar su caché de lectura (design D6, mismo patrón que Ticketing):

    ticketera.events (topic) --catalog.event.# / catalog.section.#--> catalog.cache-invalidation (quorum)
    <cola> --falla n--> <cola>.wait.<n> (clásica, TTL por mensaje = backoff con jitter) --DLX--> <cola>
    <cola> --falla 5--> <cola>.dlq (quorum, con alerta en el log)
"""

from dataclasses import dataclass, field

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange

DEFAULT_EXCHANGE = "ticketera.events"
QUORUM = {"x-queue-type": "quorum"}


async def declare_exchange(channel: AbstractChannel, exchange_name: str = DEFAULT_EXCHANGE) -> AbstractExchange:
    return await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)


@dataclass(frozen=True)
class ConsumerSpec:
    queue: str
    bindings: list[str]
    base_delay_s: float = 1.0
    max_attempts: int = 5


# `catalog.section.#` hace falta además de `catalog.event.#`: capacity_changed empieza con `catalog.section.`.
CACHE_INVALIDATION_SPEC = ConsumerSpec(
    queue="catalog.cache-invalidation", bindings=["catalog.event.#", "catalog.section.#"]
)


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

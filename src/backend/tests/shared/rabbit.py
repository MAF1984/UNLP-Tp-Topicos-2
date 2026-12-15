"""Ayudas para las pruebas contra RabbitMQ real."""

import asyncio
import time

from aio_pika.abc import AbstractConnection


async def wait_for_consumer(connection: AbstractConnection, queue: str, timeout_s: float = 10.0) -> None:
    """Espera a que `queue` tenga consumidor: recién ahí la topología está completa, con sus bindings.

    Que el exchange o la cola ya existan no alcanza: un mensaje publicado antes del binding se pierde.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        channel = await connection.channel()  # una declaración pasiva fallida cierra el canal
        try:
            declared = await channel.declare_queue(queue, passive=True)
            if declared.declaration_result.consumer_count:
                return
        except Exception:  # noqa: BLE001 - la cola todavía no existe
            pass
        finally:
            if not channel.is_closed:
                await channel.close()
        await asyncio.sleep(0.05)
    raise AssertionError(f"la cola {queue} no tuvo consumidor en {timeout_s} s")

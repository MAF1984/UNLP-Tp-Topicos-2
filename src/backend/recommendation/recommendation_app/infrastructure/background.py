"""Tareas en segundo plano de Recommendation: consumidor RabbitMQ y job periódico de co-compra."""

import asyncio
import contextlib
import logging

from recommendation_app.application.copurchase_job import CoPurchaseJob
from recommendation_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer

logger = logging.getLogger(__name__)


class BackgroundWorkers:
    def __init__(
        self,
        *,
        consumer: RabbitMQConsumer | None,
        copurchase_job: CoPurchaseJob,
        copurchase_interval_s: float = 300.0,
    ) -> None:
        self._consumer = consumer
        self._copurchase_job = copurchase_job
        self._interval_s = copurchase_interval_s
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._consumer is not None:
            try:
                await self._consumer.start()
            except Exception:
                logger.warning(
                    "RabbitMQ no disponible al arrancar; Recommendation sigue en modo degradado",
                    exc_info=True,
                )
        self._task = asyncio.create_task(self._copurchase_loop())

    async def _copurchase_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self._copurchase_job.run_once()
            except Exception:
                logger.warning("Error en CoPurchaseJob", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._interval_s)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._consumer is not None:
            await self._consumer.stop()

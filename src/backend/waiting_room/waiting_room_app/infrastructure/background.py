"""Tarea de fondo del controlador de admisión: un ciclo por segundo (design D4)."""

import asyncio
import contextlib
import logging

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.ports import EventDirectory, QueueStore
from waiting_room_app.domain.errors import QueueUnavailable
from waiting_room_app.infrastructure.metrics import Metrics

logger = logging.getLogger("waiting_room.background")


class AdmissionLoop:
    def __init__(
        self,
        controller: AdmissionController,
        store: QueueStore,
        directory: EventDirectory,
        metrics: Metrics,
        *,
        interval_s: float = 1.0,
    ) -> None:
        self._controller = controller
        self._store = store
        self._directory = directory
        self._metrics = metrics
        self._interval_s = interval_s
        self._task: asyncio.Task | None = None

    async def tick(self) -> None:
        """Un ciclo: admite y actualiza las métricas. Si `redis-queue` cae, registra el error y sigue."""
        try:
            reports = await self._controller.run_once()
            for event_id, report in reports.items():
                self._metrics.admitted.labels(event=event_id).inc(len(report.admitted))
                self._metrics.abandoned.labels(event=event_id).inc(report.abandoned)
                queued, active = await self._store.stats(event_id)
                self._metrics.queue_length.labels(event=event_id).set(queued)
                self._metrics.active.labels(event=event_id).set(active)
        except QueueUnavailable:
            logger.warning("admission cycle skipped: redis-queue unavailable")
        except Exception:  # un error inesperado no debe detener el controlador
            logger.exception("admission cycle failed")

    async def _run(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(self._interval_s)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="admission-loop")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

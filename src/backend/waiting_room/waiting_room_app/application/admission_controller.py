"""Controlador de admisión: cada ciclo pasa a los primeros de cada cola a compradores activos con un token (ADR 003)."""

import logging

from waiting_room_app.application.ports import (
    AdmissionReport,
    Capacity,
    CapacityPolicy,
    Clock,
    EventDirectory,
    QueueStore,
    TokenSigner,
)
from waiting_room_app.domain.policy import WaitingRoomSettings

logger = logging.getLogger("waiting_room.admission")


class FixedCapacityPolicy(CapacityPolicy):
    """N y K configurados por entorno (`WR_ADMIT_PER_SECOND`, `WR_MAX_ACTIVE`)."""

    def __init__(self, settings: WaitingRoomSettings) -> None:
        self._capacity = Capacity(settings.admit_per_second, settings.max_active)

    async def capacity(self, event_id: str) -> Capacity:
        return self._capacity


class AdmissionController:
    def __init__(
        self,
        *,
        store: QueueStore,
        directory: EventDirectory,
        signer: TokenSigner,
        clock: Clock,
        settings: WaitingRoomSettings,
        capacity: CapacityPolicy | None = None,
    ) -> None:
        self._store = store
        self._directory = directory
        self._signer = signer
        self._clock = clock
        self._settings = settings
        self._capacity = capacity or FixedCapacityPolicy(settings)

    async def run_once(self) -> dict[str, AdmissionReport]:
        """Un ciclo sobre los eventos publicados con cola. La atomicidad por evento la da el `QueueStore`."""
        reports: dict[str, AdmissionReport] = {}
        for event_id in await self._directory.queue_event_ids():
            capacity = await self._capacity.capacity(event_id)
            now_ms = self._clock.now_ms()
            report = await self._store.admit(
                event_id,
                now_ms,
                limit=capacity.admit_per_second,
                max_active=capacity.max_active,
                token_ttl_ms=self._settings.token_ttl_s * 1000,
                presence_timeout_ms=self._settings.presence_timeout_s * 1000,
                cycle_ms=self._settings.cycle_ms,
            )
            for admitted in report.admitted:
                token = self._signer.sign(admitted.user_id, event_id, admitted.expires_at_ms)
                ttl_ms = max(1000, admitted.expires_at_ms - now_ms)
                await self._store.set_token(event_id, admitted.user_id, token, ttl_ms)
            if report.admitted or report.abandoned or report.expired:
                logger.info(
                    "admission event=%s admitted=%d abandoned=%d expired=%d",
                    event_id,
                    len(report.admitted),
                    report.abandoned,
                    report.expired,
                )
            reports[event_id] = report
        return reports

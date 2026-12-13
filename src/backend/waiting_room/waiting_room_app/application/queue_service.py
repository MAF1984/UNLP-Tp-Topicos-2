"""Casos de uso del cliente en la cola virtual: entrar, consultar la posición y salir (ADR 003 rev. 3)."""

from collections.abc import Callable

from waiting_room_app.application.ports import Clock, EventDirectory, PollKind, PollResult, QueueStore, TokenSigner
from waiting_room_app.domain.errors import EventNotFound, NotInQueue, QueueNotRequired, TooManyRequests
from waiting_room_app.domain.models import PositionView, QueueStatus
from waiting_room_app.domain.policy import WaitingRoomSettings, suggested_poll_ms


class QueueService:
    def __init__(
        self,
        *,
        store: QueueStore,
        directory: EventDirectory,
        signer: TokenSigner,
        clock: Clock,
        settings: WaitingRoomSettings,
        rng: Callable[[], float],
    ) -> None:
        self._store = store
        self._directory = directory
        self._signer = signer
        self._clock = clock
        self._settings = settings
        self._rng = rng

    async def join(self, user_id: str, event_id: str) -> PositionView:
        info = await self._directory.get(event_id)
        if info is None or info.cancelled:
            raise EventNotFound("Evento no encontrado.")
        if not info.requires_queue:
            raise QueueNotRequired("El evento no usa sala de espera.")
        result = await self._store.join(event_id, user_id, self._clock.now_ms())
        return await self._view(event_id, user_id, result)

    async def position(self, user_id: str, event_id: str) -> PositionView:
        result = await self._store.poll(event_id, user_id, self._clock.now_ms(), self._settings.min_poll_interval_ms)
        if result.kind is PollKind.LIMITED:
            raise TooManyRequests(result.retry_after_ms or self._settings.min_poll_interval_ms)
        if result.kind is PollKind.ABSENT:
            raise NotInQueue("No estás en la cola de este evento.")
        return await self._view(event_id, user_id, result)

    async def leave(self, user_id: str, event_id: str) -> None:
        await self._store.leave(event_id, user_id)

    async def _view(self, event_id: str, user_id: str, result: PollResult) -> PositionView:
        if result.kind is PollKind.ADMITTED:
            token = await self._ensure_token(event_id, user_id, result.expires_at_ms or 0)
            return PositionView(QueueStatus.ADMITTED, admission_token=token, expires_at_ms=result.expires_at_ms)
        position = result.position or 1
        return PositionView(
            QueueStatus.WAITING,
            position=position,
            ahead=position - 1,
            poll_after_ms=suggested_poll_ms(position, self._settings, self._rng),
        )

    async def _ensure_token(self, event_id: str, user_id: str, expires_at_ms: int) -> str:
        """El mismo token en cada consulta: el primero que se firma se guarda y es el que ven todos."""
        token = await self._store.get_token(event_id, user_id)
        if token is not None:
            return token
        signed = self._signer.sign(user_id, event_id, expires_at_ms)
        ttl_ms = max(1000, expires_at_ms - self._clock.now_ms())
        return await self._store.set_token(event_id, user_id, signed, ttl_ms)

"""Dobles en memoria de los puertos del Waiting Room: mismo contrato que el adaptador Redis (ver test_store_contract)."""

from waiting_room_app.application.ports import (
    AdmissionReport,
    Admitted,
    Clock,
    EventDirectory,
    PollKind,
    PollResult,
    QueueStore,
    TokenSigner,
)
from waiting_room_app.domain.models import EventInfo


class FakeClock(Clock):
    def __init__(self, start_ms: int = 1_000_000) -> None:
        self.ms = start_ms

    def now_ms(self) -> int:
        return self.ms

    def advance(self, seconds: float) -> None:
        self.ms += int(seconds * 1000)


class InMemoryQueueStore(QueueStore):
    def __init__(self) -> None:
        self._seq: dict[str, int] = {}
        self.queue: dict[str, dict[str, int]] = {}  # evento -> {usuario: orden}
        self.seen: dict[str, dict[str, int]] = {}  # evento -> {usuario: último heartbeat (ms)}
        self.active: dict[str, dict[str, int]] = {}  # evento -> {usuario: vence (ms)}
        self.tokens: dict[tuple[str, str], str] = {}
        self.last_poll: dict[tuple[str, str], int] = {}
        self.last_cycle: dict[str, int] = {}
        self.fail = False

    def _check(self) -> None:
        if self.fail:
            from waiting_room_app.domain.errors import QueueUnavailable

            raise QueueUnavailable("redis-queue caído")

    def _rank(self, event_id: str, user_id: str) -> int:
        ordered = sorted(self.queue.get(event_id, {}), key=self.queue[event_id].__getitem__)
        return ordered.index(user_id) + 1

    async def join(self, event_id: str, user_id: str, now_ms: int) -> PollResult:
        self._check()
        if user_id in self.active.get(event_id, {}) and self.active[event_id][user_id] > now_ms:
            return PollResult(PollKind.ADMITTED, expires_at_ms=self.active[event_id][user_id])
        queue = self.queue.setdefault(event_id, {})
        if user_id not in queue:
            self._seq[event_id] = self._seq.get(event_id, 0) + 1
            queue[user_id] = self._seq[event_id]
        self.seen.setdefault(event_id, {})[user_id] = now_ms
        return PollResult(PollKind.WAITING, position=self._rank(event_id, user_id), queue_length=len(queue))

    async def poll(self, event_id: str, user_id: str, now_ms: int, min_interval_ms: int) -> PollResult:
        self._check()
        active = self.active.get(event_id, {})
        admitted = user_id in active and active[user_id] > now_ms
        if not admitted and user_id not in self.queue.get(event_id, {}):
            return PollResult(PollKind.ABSENT)
        last = self.last_poll.get((event_id, user_id))
        if last is not None and now_ms - last < min_interval_ms:
            return PollResult(PollKind.LIMITED, retry_after_ms=min_interval_ms - (now_ms - last))
        self.last_poll[(event_id, user_id)] = now_ms
        if admitted:
            return PollResult(PollKind.ADMITTED, expires_at_ms=active[user_id])
        self.seen.setdefault(event_id, {})[user_id] = now_ms
        queue = self.queue[event_id]
        return PollResult(PollKind.WAITING, position=self._rank(event_id, user_id), queue_length=len(queue))

    async def leave(self, event_id: str, user_id: str) -> None:
        self._check()
        self.queue.get(event_id, {}).pop(user_id, None)
        self.seen.get(event_id, {}).pop(user_id, None)

    async def admit(
        self,
        event_id: str,
        now_ms: int,
        *,
        limit: int,
        max_active: int,
        token_ttl_ms: int,
        presence_timeout_ms: int,
        cycle_ms: int,
    ) -> AdmissionReport:
        self._check()
        last = self.last_cycle.get(event_id)
        if last is not None and now_ms - last < cycle_ms:
            return AdmissionReport((), 0, 0)
        self.last_cycle[event_id] = now_ms
        queue, seen, active = self.queue.setdefault(event_id, {}), self.seen.setdefault(event_id, {}), self.active.setdefault(event_id, {})
        abandoned = [u for u in queue if seen.get(u, 0) < now_ms - presence_timeout_ms]
        for user in abandoned:
            queue.pop(user), seen.pop(user, None)
        expired = [u for u, exp in active.items() if exp <= now_ms]
        for user in expired:
            active.pop(user)
            self.tokens.pop((event_id, user), None)
        free = max(0, min(limit, max_active - len(active)))
        admitted = []
        for user in sorted(queue, key=queue.__getitem__)[:free]:
            queue.pop(user), seen.pop(user, None)
            active[user] = now_ms + token_ttl_ms
            admitted.append(Admitted(user, active[user]))
        return AdmissionReport(tuple(admitted), len(abandoned), len(expired))

    async def release(self, event_id: str, user_id: str) -> bool:
        self._check()
        self.tokens.pop((event_id, user_id), None)
        return self.active.get(event_id, {}).pop(user_id, None) is not None

    async def get_token(self, event_id: str, user_id: str) -> str | None:
        self._check()
        return self.tokens.get((event_id, user_id))

    async def set_token(self, event_id: str, user_id: str, token: str, ttl_ms: int) -> str:
        self._check()
        return self.tokens.setdefault((event_id, user_id), token)

    async def stats(self, event_id: str) -> tuple[int, int]:
        self._check()
        return len(self.queue.get(event_id, {})), len(self.active.get(event_id, {}))


class InMemoryEventDirectory(EventDirectory):
    def __init__(self) -> None:
        self.events: dict[str, EventInfo] = {}

    async def upsert(self, info: EventInfo) -> bool:
        current = self.events.get(info.event_id)
        if current is not None and current.version_ms > info.version_ms:
            return False
        self.events[info.event_id] = info
        return True

    async def get(self, event_id: str) -> EventInfo | None:
        return self.events.get(event_id)

    async def queue_event_ids(self) -> list[str]:
        return [e.event_id for e in self.events.values() if e.requires_queue and e.status == "PUBLISHED"]


class FakeTokenSigner(TokenSigner):
    def __init__(self) -> None:
        self.signed: list[tuple[str, str, int]] = []

    def sign(self, user_id: str, event_id: str, expires_at_ms: int) -> str:
        self.signed.append((user_id, event_id, expires_at_ms))
        return f"token:{user_id}:{event_id}:{expires_at_ms}:{len(self.signed)}"

    def jwks(self) -> dict:
        return {"keys": []}

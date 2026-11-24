import json
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ticketing_app.application.event_naming import event_version
from ticketing_app.application.ports import Clock, InboxGuard, Outbox, OutboxMessage
from ticketing_app.infrastructure.tracing import trace_id_var


class PostgresOutbox(Outbox):
    """Transactional Outbox (D9): las filas viven en la transacción del UnitOfWork, junto al cambio de estado."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def add(self, event_type: str, aggregate_id: str, payload: dict) -> None:
        event_version(event_type)  # valida <contexto>.<entidad>.<hecho>.v<N>
        await self._conn.execute(
            text(
                "INSERT INTO outbox (id, aggregate_id, type, payload, trace_id, created_at) "
                "VALUES (:id, :a, :t, CAST(:p AS jsonb), :trace, :now)"
            ),
            {"id": uuid.uuid4(), "a": aggregate_id, "t": event_type, "p": json.dumps(payload),
             "trace": trace_id_var.get() or str(uuid.uuid4()), "now": self._clock.now()},
        )

    async def claim_pending(self, limit: int) -> list[OutboxMessage]:
        rows = await self._conn.execute(
            text(
                "SELECT id, aggregate_id, type, payload, trace_id, created_at, attempts FROM outbox "
                "WHERE published_at IS NULL ORDER BY seq LIMIT :n FOR UPDATE SKIP LOCKED"
            ),
            {"n": limit},
        )
        return [
            OutboxMessage(
                message_id=str(r.id), type=r.type, version=event_version(r.type), aggregate_id=r.aggregate_id,
                occurred_at=r.created_at, trace_id=r.trace_id,
                payload=json.loads(r.payload) if isinstance(r.payload, str) else r.payload, attempts=r.attempts,
            )
            for r in rows.all()
        ]

    async def mark_published(self, message_id: str, now: datetime) -> None:
        await self._conn.execute(
            text("UPDATE outbox SET published_at = :now WHERE id = :id"), {"now": now, "id": uuid.UUID(message_id)}
        )

    async def record_failure(self, message_id: str, error: str) -> None:
        await self._conn.execute(
            text("UPDATE outbox SET attempts = attempts + 1, last_error = :e WHERE id = :id"),
            {"e": error[:1000], "id": uuid.UUID(message_id)},
        )


class PostgresInboxGuard(InboxGuard):
    """Inbox idempotente: la fila se inserta en la misma transacción que el efecto, así un rollback la deshace."""

    def __init__(self, conn: AsyncConnection, clock: Clock):
        self._conn = conn
        self._clock = clock

    async def first_time(self, message_id: str, consumer: str) -> bool:
        inserted = await self._conn.execute(
            text(
                "INSERT INTO inbox (message_id, consumer, received_at) VALUES (:m, :c, :now) "
                "ON CONFLICT (message_id, consumer) DO NOTHING RETURNING 1"
            ),
            {"m": message_id, "c": consumer, "now": self._clock.now()},
        )
        return inserted.first() is not None

import json
import math
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ticketing_app.application.ports import (
    IdempotencyDecision,
    IdempotencyOutcome,
    IdempotencyRequest,
    IdempotencyStore,
)

LOCK = timedelta(seconds=30)
RETENTION = timedelta(hours=24)
PK = "user_id = :u AND method = :m AND route = :r AND key = :k"


def _pk(request: IdempotencyRequest) -> dict:
    return {"u": request.user_id, "m": request.method, "r": request.route, "k": request.key}


class PostgresIdempotencyStore(IdempotencyStore):
    """Idempotency-Key en PostgreSQL (D6). Todos los instantes llegan por parámetro desde el puerto Clock.

    - `begin` y `release` usan SIEMPRE su propia transacción, confirmada de inmediato, para que las
      solicitudes paralelas vean la fila y para que un rollback del efecto no deshaga la reserva de la clave.
    - `complete` participa de la transacción del efecto de negocio cuando el almacén está ligado a un UnitOfWork
      (`conn`); así la respuesta se guarda atómicamente con el efecto.
    """

    def __init__(self, engine: AsyncEngine, conn: AsyncConnection | None = None):
        self._engine = engine
        self._conn = conn

    async def begin(self, request: IdempotencyRequest, now: datetime) -> IdempotencyDecision:
        async with self._engine.begin() as conn:
            return await self._begin(conn, request, now)

    async def _begin(self, conn: AsyncConnection, request: IdempotencyRequest, now: datetime) -> IdempotencyDecision:
        params = {**_pk(request), "h": request.request_hash, "locked": now + LOCK, "now": now}
        for _ in range(3):  # el reintento solo cubre una fila borrada (release) entre el INSERT y el SELECT
            inserted = await conn.execute(
                text(
                    "INSERT INTO idempotency_key (user_id, method, route, key, request_hash, status, locked_until, created_at) "
                    "VALUES (:u, :m, :r, :k, :h, 'IN_PROGRESS', :locked, :now) "
                    "ON CONFLICT (user_id, method, route, key) DO NOTHING RETURNING 1"
                ),
                params,
            )
            if inserted.first() is not None:
                return IdempotencyDecision(IdempotencyOutcome.STARTED)
            row = (
                await conn.execute(
                    text(f"SELECT request_hash, status, response_status, response_body, locked_until, created_at "
                         f"FROM idempotency_key WHERE {PK} FOR UPDATE"),
                    params,
                )
            ).mappings().first()
            if row is None:
                continue
            return await self._decide(conn, row, params, now, request)
        raise RuntimeError("No se pudo reservar la Idempotency-Key")

    async def _decide(self, conn, row, params, now, request) -> IdempotencyDecision:
        if row["created_at"] + RETENTION <= now:  # retención de 24 h vencida: se trata como nueva
            await conn.execute(
                text(f"UPDATE idempotency_key SET request_hash = :h, status = 'IN_PROGRESS', response_status = NULL, "
                     f"response_body = NULL, locked_until = :locked, created_at = :now WHERE {PK}"),
                params,
            )
            return IdempotencyDecision(IdempotencyOutcome.STARTED)
        if row["request_hash"] != request.request_hash:
            return IdempotencyDecision(IdempotencyOutcome.REUSED)
        if row["status"] == "COMPLETED":
            body = row["response_body"]
            return IdempotencyDecision(
                IdempotencyOutcome.REPLAY,
                response_status=row["response_status"],
                response_body=json.loads(body) if isinstance(body, str) else body,
            )
        if row["locked_until"] > now:
            remaining = math.ceil((row["locked_until"] - now).total_seconds())
            return IdempotencyDecision(IdempotencyOutcome.IN_PROGRESS, retry_after=max(1, remaining))
        # IN_PROGRESS con el lock vencido (el proceso murió): se retoma; FOR UPDATE garantiza un solo ganador.
        await conn.execute(text(f"UPDATE idempotency_key SET locked_until = :locked WHERE {PK}"), params)
        return IdempotencyDecision(IdempotencyOutcome.STARTED)

    async def complete(
        self, request: IdempotencyRequest, response_status: int, response_body: dict, now: datetime
    ) -> None:
        statement = text(
            f"UPDATE idempotency_key SET status = 'COMPLETED', response_status = :s, "
            f"response_body = CAST(:b AS jsonb) WHERE {PK}"
        )
        params = {**_pk(request), "s": response_status, "b": json.dumps(response_body)}
        if self._conn is not None:
            await self._conn.execute(statement, params)
        else:
            async with self._engine.begin() as conn:
                await conn.execute(statement, params)

    async def release(self, request: IdempotencyRequest) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(text(f"DELETE FROM idempotency_key WHERE {PK}"), _pk(request))

    async def purge_expired(self, now: datetime) -> int:
        statement = text("DELETE FROM idempotency_key WHERE created_at <= :cutoff")
        if self._conn is not None:
            result = await self._conn.execute(statement, {"cutoff": now - RETENTION})
        else:
            async with self._engine.begin() as conn:
                result = await conn.execute(statement, {"cutoff": now - RETENTION})
        return result.rowcount

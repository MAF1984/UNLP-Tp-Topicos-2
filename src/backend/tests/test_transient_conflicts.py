"""Tarea 10.11 (ampliada): los deadlocks y conflictos de serialización de PostgreSQL se reintentan en el momento."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from tests.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


class FakePgError(Exception):
    """Un error de la base con SQLSTATE, como los de asyncpg (DeadlockDetectedError = 40P01)."""

    def __init__(self, sqlstate: str):
        super().__init__(f"pg {sqlstate}")
        self.sqlstate = sqlstate


class Wrapped(Exception):
    """Como DBAPIError de SQLAlchemy: envuelve el error original en `.orig`."""

    def __init__(self, orig: Exception):
        super().__init__("wrapped")
        self.orig = orig


def envelope():
    return {"message_id": str(uuid.uuid4()), "type": "x.y.z.v1", "payload": {}}


def test_se_reconocen_los_conflictos_transitorios_aunque_vengan_envueltos():
    """
    GIVEN errores con SQLSTATE 40P01 (deadlock) y 40001 (serialización), directos y envueltos en `.orig` o `__cause__`
    WHEN se clasifican
    THEN son transitorios; otro SQLSTATE o un error cualquiera no lo son
    """
    from app.application.transient_errors import is_transient_conflict

    assert is_transient_conflict(FakePgError("40P01")) and is_transient_conflict(FakePgError("40001"))
    assert is_transient_conflict(Wrapped(FakePgError("40P01")))
    try:
        try:
            raise FakePgError("40P01")
        except FakePgError as inner:
            raise RuntimeError("otro") from inner
    except RuntimeError as chained:
        assert is_transient_conflict(chained)
    assert not is_transient_conflict(FakePgError("23505")) and not is_transient_conflict(ValueError("x"))


@pytest.mark.asyncio
async def test_process_event_retrying_reintenta_en_el_momento_un_deadlock_y_el_efecto_ocurre_una_vez():
    """
    GIVEN un handler cuya primera ejecución falla con DeadlockDetectedError (40P01)
    WHEN se procesa con process_event_retrying
    THEN se reintenta en una transacción nueva, el efecto ocurre una sola vez y el inbox no queda marcado por el intento fallido
    """
    from app.application.event_consumer import process_event_retrying

    db, calls, effects = InMemoryDb(), [], []

    async def handler(uow, message):
        calls.append(1)
        if len(calls) == 1:
            raise Wrapped(FakePgError("40P01"))
        effects.append(message["message_id"])

    message = envelope()
    assert await process_event_retrying(lambda: FakeUnitOfWork(db), message, "ticketing", handler) is True
    assert len(calls) == 2 and effects == [message["message_id"]]
    assert await process_event_retrying(lambda: FakeUnitOfWork(db), message, "ticketing", handler) is False


@pytest.mark.asyncio
async def test_un_error_que_no_es_transitorio_no_se_reintenta_y_el_tope_de_intentos_se_respeta():
    """
    GIVEN un handler que falla con un error de datos y otro que sigue con deadlock
    WHEN se procesan
    THEN el primero se propaga en el primer intento; el segundo se reintenta 3 veces y entonces se propaga
    """
    from app.application.event_consumer import process_event_retrying

    db, data_calls, dead_calls = InMemoryDb(), [], []

    async def broken(uow, message):
        data_calls.append(1)
        raise FakePgError("23505")

    async def always_deadlock(uow, message):
        dead_calls.append(1)
        raise FakePgError("40P01")

    with pytest.raises(FakePgError):
        await process_event_retrying(lambda: FakeUnitOfWork(db), envelope(), "ticketing", broken)
    with pytest.raises(FakePgError):
        await process_event_retrying(lambda: FakeUnitOfWork(db), envelope(), "ticketing", always_deadlock)
    assert len(data_calls) == 1 and len(dead_calls) == 3


@pytest.mark.asyncio
async def test_un_deadlock_real_de_postgresql_se_reintenta_y_el_handler_termina(engine):
    """
    GIVEN un handler que toma dos filas en un orden y una transacción rival que las toma en el orden opuesto (deadlock real)
    WHEN corren a la vez y PostgreSQL aborta a una de las dos con DeadlockDetectedError
    THEN process_event_retrying completa el mensaje con un efecto (reintentándolo si fue la víctima) sin propagar el error
    """
    from app.application.event_consumer import process_event_retrying
    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    first, second = uuid.uuid4(), uuid.uuid4()
    async with engine.begin() as conn:
        for ident in (first, second):
            await conn.execute(
                text("INSERT INTO outbox (id, aggregate_id, type, payload, trace_id, created_at) "
                     "VALUES (:i, 'agg', 'a.b.c.v1', '{}', 't', now())"), {"i": ident})
    attempts, effects = [], []

    async def handler(uow, message):
        attempts.append(1)
        await uow._conn.execute(text("SELECT 1 FROM outbox WHERE id = :i FOR UPDATE"), {"i": first})
        await asyncio.sleep(0.1)
        await uow._conn.execute(text("SELECT 1 FROM outbox WHERE id = :i FOR UPDATE"), {"i": second})
        effects.append(message["message_id"])

    async def rival():
        async with engine.connect() as conn, conn.begin():
            await conn.execute(text("SELECT 1 FROM outbox WHERE id = :i FOR UPDATE"), {"i": second})
            await asyncio.sleep(0.3)
            try:
                await conn.execute(text("SELECT 1 FROM outbox WHERE id = :i FOR UPDATE"), {"i": first})
            except Exception:  # noqa: BLE001 - si la víctima fue el rival, el handler sigue solo
                return "victima"
        return "ok"

    message = envelope()
    processed, rival_result = await asyncio.gather(
        process_event_retrying(lambda: PostgresUnitOfWork(engine), message, "ticketing", handler), rival()
    )

    assert processed is True and effects == [message["message_id"]]
    assert (len(attempts), rival_result) in {(2, "ok"), (1, "victima")}  # una de las dos fue la víctima del deadlock

"""Tarea 7.3: Outbox e InboxGuard sobre el UnitOfWork (envelope de D9, atomicidad, deduplicación)."""

import uuid

import pytest
from sqlalchemy import text

from tests.ticketing.contract_outbox import ORDER_PAID, check_envelope_and_lifecycle, check_rejects_unversioned_events
from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import scalar


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


@pytest.mark.asyncio
async def test_el_fake_cumple_el_contrato_del_outbox(clock):
    """GIVEN el Outbox en memoria WHEN se recorre el ciclo de vida THEN cumple el contrato de D9"""
    db = InMemoryDb()
    await check_envelope_and_lifecycle(lambda: FakeUnitOfWork(db, clock=clock), clock)
    await check_rejects_unversioned_events(lambda: FakeUnitOfWork(db, clock=clock))


@pytest.mark.asyncio
async def test_postgres_cumple_el_contrato_del_outbox(pg_uow, clock):
    """GIVEN el Outbox PostgreSQL WHEN se recorre el ciclo de vida THEN cumple el mismo contrato de D9"""
    await check_envelope_and_lifecycle(pg_uow, clock)
    await check_rejects_unversioned_events(pg_uow)


@pytest.mark.asyncio
async def test_el_evento_se_guarda_en_la_misma_transaccion_que_el_cambio_de_estado(pg_uow, engine):
    """
    GIVEN un cambio de estado (una fila en idempotency_key) y un evento en el Outbox en la misma transacción
    WHEN la transacción hace rollback
    THEN no queda ni el cambio ni el evento; con commit quedan los dos
    """
    async def change(uow, key):
        await uow.outbox.add(ORDER_PAID, key, {"k": key})
        await uow._conn.execute(  # el "cambio de estado": una fila cualquiera de la misma transacción
            text("INSERT INTO inbox (message_id, consumer, received_at) VALUES (:m, 'efecto', now())"), {"m": key}
        )

    lost, kept = str(uuid.uuid4()), str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        async with pg_uow() as uow:
            await change(uow, lost)
            raise RuntimeError("falla antes del commit")
    async with pg_uow() as uow:
        await change(uow, kept)

    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE aggregate_id = :a", a=lost) == 0
    assert await scalar(engine, "SELECT count(*) FROM inbox WHERE message_id = :a", a=lost) == 0
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE aggregate_id = :a", a=kept) == 1
    assert await scalar(engine, "SELECT count(*) FROM inbox WHERE message_id = :a", a=kept) == 1


@pytest.mark.asyncio
async def test_el_trace_id_sale_del_request_id_en_curso(pg_uow, engine):
    """
    GIVEN un X-Request-ID registrado para el request en curso
    WHEN se agrega un evento al Outbox
    THEN el envelope guarda ese valor como trace_id (D9)
    """
    from ticketing_app.infrastructure.tracing import trace_id_var

    token = trace_id_var.set("req-123")
    try:
        async with pg_uow() as uow:
            await uow.outbox.add(ORDER_PAID, "agg-1", {})
    finally:
        trace_id_var.reset(token)
    assert await scalar(engine, "SELECT trace_id FROM outbox WHERE aggregate_id = 'agg-1'") == "req-123"


@pytest.mark.asyncio
async def test_inbox_deduplica_por_mensaje_y_consumidor_en_la_misma_transaccion_del_efecto(pg_uow, engine):
    """
    GIVEN un message_id procesado por el consumidor C1
    WHEN llega de nuevo a C1, llega a C2, o el procesamiento original hizo rollback
    THEN C1 lo ve como duplicado, C2 como nuevo, y tras un rollback se puede reprocesar
    """
    message = str(uuid.uuid4())
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(message, "C1") is True
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(message, "C1") is False
        assert await uow.inbox.first_time(message, "C2") is True

    retried = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        async with pg_uow() as uow:
            assert await uow.inbox.first_time(retried, "C1") is True
            raise RuntimeError("el efecto falló")
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(retried, "C1") is True  # el rollback también deshizo el inbox

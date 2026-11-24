"""Tarea 6.2: IdempotencyStore PostgreSQL (D6): cada rama, transacción propia, atomicidad con el efecto de negocio."""

import asyncio
import uuid
from collections import Counter

import pytest
from sqlalchemy import text

from tests.ticketing.contract_idempotency import check_branches, check_lock_and_retention, check_purge, req
from tests.ticketing.support_ticketing import make_event, scalar, seed_event
from ticketing_app.application.ports import IdempotencyOutcome as O


@pytest.fixture
def store(engine):
    from ticketing_app.infrastructure.adapters.postgres.idempotency import PostgresIdempotencyStore

    return PostgresIdempotencyStore(engine)


@pytest.mark.asyncio
async def test_cumple_el_contrato_de_las_ramas_de_d6(store, clock):
    """
    GIVEN el almacén PostgreSQL
    WHEN se recorren STARTED, IN_PROGRESS, REPLAY, REUSED, release y usuarios/rutas distintos
    THEN cumple el mismo contrato que el fake
    """
    await check_branches(store, clock)


@pytest.mark.asyncio
async def test_retoma_locks_vencidos_y_vence_a_las_24_horas(store, clock):
    """
    GIVEN claves con lock vencido y claves de más de 24 h
    WHEN se llama begin avanzando el Clock
    THEN se retoma o se trata como nueva, según el contrato compartido
    """
    await check_lock_and_retention(store, clock)


@pytest.mark.asyncio
async def test_purge_expired_borra_solo_las_claves_de_mas_de_24_horas(store, clock):
    """
    GIVEN una clave de más de 24 h y otra reciente
    WHEN se llama purge_expired
    THEN borra únicamente la vencida y devuelve cuántas borró, según el contrato compartido
    """
    await check_purge(store, clock)


@pytest.mark.asyncio
async def test_begin_se_confirma_en_su_propia_transaccion(store, engine, clock):
    """
    GIVEN un begin sin ningún UnitOfWork abierto
    WHEN otra conexión consulta la tabla enseguida
    THEN la fila IN_PROGRESS ya es visible (commit inmediato), con locked_until = now + 30 s
    """
    request = req(key=str(uuid.uuid4()))
    await store.begin(request, clock.now())
    assert await scalar(engine, "SELECT status FROM idempotency_key WHERE key = :k", k=request.key) == "IN_PROGRESS"
    seconds = await scalar(engine, "SELECT extract(epoch FROM locked_until - created_at) FROM idempotency_key WHERE key = :k", k=request.key)
    assert int(seconds) == 30


@pytest.mark.asyncio
async def test_diez_begin_en_paralelo_dejan_un_solo_ganador(store, clock):
    """
    GIVEN la misma clave y el mismo payload
    WHEN 10 begin corren en paralelo
    THEN exactamente 1 recibe STARTED y los otros 9 IN_PROGRESS (nadie ejecuta dos veces)
    """
    request = req(key=str(uuid.uuid4()))
    decisions = await asyncio.gather(*[store.begin(request, clock.now()) for _ in range(10)])
    assert Counter(d.outcome for d in decisions) == {O.STARTED: 1, O.IN_PROGRESS: 9}
    assert all(d.retry_after >= 1 for d in decisions if d.outcome == O.IN_PROGRESS)


@pytest.mark.asyncio
async def test_complete_dentro_del_unit_of_work_se_revierte_con_el_efecto(engine, store, clock):
    """
    GIVEN una clave STARTED y un UnitOfWork que la completa y luego falla
    WHEN el bloque lanza una excepción (rollback)
    THEN la clave sigue IN_PROGRESS; si el bloque termina bien, queda COMPLETED con la respuesta guardada
    """
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    request = req(key=str(uuid.uuid4()))
    await store.begin(request, clock.now())
    with pytest.raises(RuntimeError):
        async with PostgresUnitOfWork(engine) as uow:
            await uow.idempotency.complete(request, 201, {"a": 1}, clock.now())
            raise RuntimeError("falla el efecto de negocio")
    assert await scalar(engine, "SELECT status FROM idempotency_key WHERE key = :k", k=request.key) == "IN_PROGRESS"

    async with PostgresUnitOfWork(engine) as uow:
        await uow.idempotency.complete(request, 201, {"a": 1}, clock.now())
    replay = await store.begin(request, clock.now())
    assert (replay.outcome, replay.response_status, replay.response_body) == (O.REPLAY, 201, {"a": 1})


@pytest.mark.asyncio
async def test_funciona_junto_a_un_efecto_de_negocio_real(engine, store, clock):
    """
    GIVEN un evento sembrado
    WHEN la clave se reserva y el esquema queda limpio entre tests
    THEN la tabla de claves participa del truncado del arnés (sin filtraciones entre tests)
    """
    await seed_event(engine, make_event(seats=("A1",)))
    await store.begin(req(key=str(uuid.uuid4())), clock.now())
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM idempotency_key")) == 1

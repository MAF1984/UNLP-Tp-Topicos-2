"""`UnitOfWork.after_commit`: acciones que corren solo si la transacción se confirmó (design D7)."""

import logging

import pytest
from sqlalchemy import text

from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb


@pytest.fixture(params=["fake", "postgres"])
def uow_factory(request, clock):
    if request.param == "fake":
        db = InMemoryDb()
        return lambda: FakeUnitOfWork(db, clock)
    engine = request.getfixturevalue("engine")
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


@pytest.mark.asyncio
async def test_la_accion_corre_solo_despues_de_confirmar(uow_factory):
    events = []

    async with uow_factory() as uow:
        uow.after_commit(lambda: _record(events, "accion"))
        events.append("dentro-del-bloque")
        assert "accion" not in events  # todavía no se confirmó

    assert events == ["dentro-del-bloque", "accion"]


@pytest.mark.asyncio
async def test_las_acciones_corren_en_el_orden_en_que_se_registraron(uow_factory):
    events = []

    async with uow_factory() as uow:
        for name in ("primera", "segunda", "tercera"):
            uow.after_commit(lambda name=name: _record(events, name))

    assert events == ["primera", "segunda", "tercera"]


@pytest.mark.asyncio
async def test_ante_un_error_hay_rollback_y_la_accion_no_corre(uow_factory):
    events = []

    with pytest.raises(RuntimeError):
        async with uow_factory() as uow:
            uow.after_commit(lambda: _record(events, "accion"))
            raise RuntimeError("falla del efecto")

    assert events == []


@pytest.mark.asyncio
async def test_una_accion_que_falla_no_deshace_la_transaccion_ni_corta_a_las_demas(uow_factory, caplog):
    events = []

    async def broken():
        raise RuntimeError("redis caído")

    with caplog.at_level(logging.WARNING, logger="ticketing.uow"):
        async with uow_factory() as uow:
            uow.after_commit(broken)
            uow.after_commit(lambda: _record(events, "siguiente"))

    assert events == ["siguiente"]  # el bloque terminó sin error y la siguiente acción corrió
    assert any("redis caído" in r.getMessage() or "after_commit" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_en_postgres_la_accion_ve_los_datos_ya_confirmados(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    seen = []

    async def check():
        async with engine.connect() as conn:
            seen.append(await conn.scalar(text("SELECT count(*) FROM inbox WHERE message_id = 'm-1'")))

    async with PostgresUnitOfWork(engine, clock=clock) as uow:
        await uow.inbox.first_time("m-1", "test")
        uow.after_commit(check)

    assert seen == [1]  # una conexión distinta ya ve la fila: la acción corre después del commit


async def _record(events, name):
    events.append(name)

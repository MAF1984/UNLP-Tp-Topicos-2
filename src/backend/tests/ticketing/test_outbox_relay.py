"""Tareas 7.1 y 7.4: relay del Outbox (polling con FOR UPDATE SKIP LOCKED) con un publicador fake."""

import asyncio

import pytest

from tests.ticketing.contract_outbox import ORDER_PAID
from tests.ticketing.fakes_ticketing import FakeEventPublisher
from tests.ticketing.support_ticketing import scalar


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


def make_relay(pg_uow, clock, publisher):
    from ticketing_app.application.outbox_relay import OutboxRelay

    return OutboxRelay(uow_factory=pg_uow, publisher=publisher, clock=clock)


async def add_events(pg_uow, count, prefix="agg"):
    async with pg_uow() as uow:
        for i in range(count):
            await uow.outbox.add(ORDER_PAID, f"{prefix}-{i}", {"n": i})


@pytest.mark.asyncio
async def test_el_relay_publica_y_marca_published_at(pg_uow, engine, clock):
    """
    GIVEN 3 eventos pendientes en el Outbox
    WHEN corre el relay una vez
    THEN publica los 3 en orden con su envelope y marca published_at; una segunda corrida no publica nada
    """
    await add_events(pg_uow, 3)
    publisher = FakeEventPublisher()
    relay = make_relay(pg_uow, clock, publisher)

    assert await relay.run_once() == 3
    assert [m.aggregate_id for m in publisher.published] == ["agg-0", "agg-1", "agg-2"]
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE published_at IS NOT NULL") == 3
    assert await scalar(engine, "SELECT published_at FROM outbox LIMIT 1") == clock.now()
    assert await relay.run_once() == 0
    assert len(publisher.published) == 3


@pytest.mark.asyncio
async def test_un_corte_entre_el_commit_y_la_publicacion_no_pierde_el_evento(pg_uow, engine, clock):
    """
    GIVEN un cambio de estado ya confirmado con su evento, y un proceso que muere antes de publicar
    WHEN arranca otro relay más tarde
    THEN el evento sigue pendiente y se publica (at-least-once, sin pérdida)
    """
    await add_events(pg_uow, 1)
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE published_at IS NULL") == 1  # nadie publicó

    publisher = FakeEventPublisher()
    assert await make_relay(pg_uow, clock, publisher).run_once() == 1
    assert [m.aggregate_id for m in publisher.published] == ["agg-0"]


@pytest.mark.asyncio
async def test_si_el_publicador_falla_el_evento_queda_pendiente_y_se_reintenta(pg_uow, engine, clock):
    """
    GIVEN un broker caído (el publicador lanza) con 2 eventos pendientes
    WHEN corre el relay y luego el broker se recupera
    THEN el primero registra el intento y el error, el segundo no se publica (se conserva el orden),
         y en la siguiente corrida salen los dos
    """
    await add_events(pg_uow, 2)
    publisher = FakeEventPublisher(fail_times=1)
    relay = make_relay(pg_uow, clock, publisher)

    assert await relay.run_once() == 0
    assert await scalar(engine, "SELECT attempts FROM outbox WHERE aggregate_id = 'agg-0'") == 1
    assert "caído" in await scalar(engine, "SELECT last_error FROM outbox WHERE aggregate_id = 'agg-0'")
    assert await scalar(engine, "SELECT attempts FROM outbox WHERE aggregate_id = 'agg-1'") == 0

    assert await relay.run_once() == 2
    assert [m.aggregate_id for m in publisher.published] == ["agg-0", "agg-1"]


@pytest.mark.asyncio
async def test_dos_relays_en_paralelo_no_duplican_ningun_evento(pg_uow, engine, clock):
    """
    GIVEN 20 eventos pendientes y dos relays con lotes de 10 que publican con latencia
    WHEN corren a la vez
    THEN cada evento se publica exactamente una vez (FOR UPDATE SKIP LOCKED): 20 ids distintos en total
    """
    await add_events(pg_uow, 20)
    publisher = FakeEventPublisher(delay=0.05)
    first, second = make_relay(pg_uow, clock, publisher), make_relay(pg_uow, clock, publisher)

    counts = await asyncio.gather(first.run_once(batch_size=10), second.run_once(batch_size=10))

    assert sum(counts) == 20
    ids = [m.message_id for m in publisher.published]
    assert len(ids) == 20 and len(set(ids)) == 20
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE published_at IS NULL") == 0


@pytest.mark.asyncio
async def test_run_forever_sondea_cada_intervalo_y_se_detiene(pg_uow, clock):
    """
    GIVEN el relay en bucle con intervalo de 1 s (aquí 0,05 s)
    WHEN se agrega un evento mientras corre y luego se pide detener
    THEN lo publica en un intervalo y termina ordenadamente
    """
    publisher = FakeEventPublisher()
    relay = make_relay(pg_uow, clock, publisher)
    stop = asyncio.Event()
    task = asyncio.create_task(relay.run_forever(stop, interval=0.05))
    await asyncio.sleep(0.1)
    await add_events(pg_uow, 1)
    for _ in range(40):
        if publisher.published:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert [m.aggregate_id for m in publisher.published] == ["agg-0"]

"""Tarea 6.4: limpieza de claves de más de 24 h dentro del ciclo de fondo (D12)."""

import uuid

import pytest

from tests.contract_idempotency import USER_1, req
from tests.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


@pytest.mark.asyncio
async def test_el_servicio_de_limpieza_borra_solo_las_claves_vencidas(clock):
    """
    GIVEN una clave de hace 25 h y otra de hace 1 h
    WHEN corre IdempotencyCleanupService.run_once() (parte del ciclo de D12)
    THEN borra únicamente la vencida, devuelve 1 y una segunda corrida devuelve 0
    """
    from app.application.idempotency_cleanup import IdempotencyCleanupService

    db = InMemoryDb()
    store = FakeUnitOfWork(db).idempotency
    await store.begin(req(key="vieja"), clock.now())
    clock.advance(hours=24)
    await store.begin(req(key="reciente"), clock.now())
    clock.advance(hours=1)

    service = IdempotencyCleanupService(uow_factory=lambda: FakeUnitOfWork(db), clock=clock)
    assert await service.run_once() == 1
    assert await service.run_once() == 0
    assert {pk[3] for pk in db.idempotency} == {"reciente"}


@pytest.mark.asyncio
async def test_la_limpieza_corre_sobre_postgres(engine, clock):
    """
    GIVEN una clave PostgreSQL de más de 24 h
    WHEN corre el servicio de limpieza con el UnitOfWork real
    THEN la fila se borra en una transacción y las vigentes se conservan
    """
    from app.application.idempotency_cleanup import IdempotencyCleanupService
    from app.infrastructure.adapters.postgres.idempotency import PostgresIdempotencyStore
    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    store = PostgresIdempotencyStore(engine)
    old = req(key=str(uuid.uuid4()), user=USER_1)
    await store.begin(old, clock.now())
    clock.advance(hours=25)
    fresh = req(key=str(uuid.uuid4()), user=USER_1)
    await store.begin(fresh, clock.now())

    service = IdempotencyCleanupService(uow_factory=lambda: PostgresUnitOfWork(engine), clock=clock)
    assert await service.run_once() == 1
    assert (await store.begin(fresh, clock.now())).outcome.value == "IN_PROGRESS"

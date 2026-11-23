"""Repositorios de órdenes, tickets y reembolsos (tareas 10.1 y 10.2): contratos compartidos entre el fake y PostgreSQL."""

import pytest

from tests import contract_orders as contract
from tests.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

CHECKS = [contract.check_order_repository, contract.check_payment_id_clears_the_retry, contract.check_retry_claims,
          contract.check_defer_release_and_schedule, contract.check_tickets_and_refunds]


@pytest.mark.asyncio
@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
async def test_el_fake_cumple_el_contrato(clock, check):
    """GIVEN los repositorios en memoria WHEN se ejecuta {check} THEN cumple el contrato compartido"""
    db = InMemoryDb()
    await check(lambda: FakeUnitOfWork(db, clock), clock)


@pytest.mark.asyncio
@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
async def test_postgres_cumple_el_contrato(engine, clock, check):
    """GIVEN los repositorios PostgreSQL WHEN se ejecuta {check} THEN cumple el mismo contrato que el fake"""
    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    await check(lambda: PostgresUnitOfWork(engine, clock=clock), clock)


@pytest.mark.asyncio
async def test_dos_claims_en_paralelo_no_reclaman_la_misma_orden(engine, clock):
    """
    GIVEN 6 órdenes con reintento vencido
    WHEN dos instancias reclaman en paralelo con lotes de 4
    THEN ninguna orden se reclama dos veces (FOR UPDATE SKIP LOCKED) y entre las dos reclaman las 6
    """
    import asyncio

    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    for _ in range(6):
        await contract.seed_order(uow_factory, clock)

    async def claim():
        async with uow_factory() as uow:
            claimed = await uow.orders.claim_payment_retries(clock.now(), contract.LEASE, 4)
            await asyncio.sleep(0.05)  # retiene el bloqueo para que la otra instancia compita
            return [o.order_id for o in claimed]

    first, second = await asyncio.gather(claim(), claim())
    assert not set(first) & set(second) and len(first) + len(second) == 6

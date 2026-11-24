"""Tarea 8.8: resolución de pagos UNKNOWN por lookup(idempotency_key), sin un segundo cobro."""

import uuid

import pytest

from payments_app.domain.payment import PaymentStatus
from tests.payments.fakes_payments import FakeUnitOfWork, InMemoryDb
from tests.payments.support_payments import SECRET


async def unknown_payment(db, clock, **gateway_kwargs):
    from payments_app.application.payment_service import PaymentService
    from payments_app.application.unknown_resolver import UnknownPaymentResolver
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    gateway = MockPaymentGateway(secret=SECRET, behavior="timeout", **gateway_kwargs)
    uow = lambda: FakeUnitOfWork(db, clock)  # noqa: E731
    service = PaymentService(uow, gateway, clock, timeout_s=0.05)
    outcome = await service.create_payment(order_id=uuid.uuid4(), amount_minor=4600, currency="ARS", idempotency_key="k1")
    assert outcome.payment.status == PaymentStatus.UNKNOWN
    return UnknownPaymentResolver(uow, gateway, clock), gateway, outcome.payment


@pytest.mark.asyncio
async def test_un_unknown_aprobado_pasa_a_succeeded_con_un_unico_cobro(clock):
    """
    GIVEN un pago UNKNOWN que la pasarela había aprobado
    WHEN corre el job de resolución
    THEN pasa a SUCCEEDED, publica payments.payment.succeeded.v1 una vez y la pasarela sigue con un solo cobro
    """
    db = InMemoryDb()
    resolver, gateway, payment = await unknown_payment(db, clock, timeout_resolves_to="succeeded")

    assert await resolver.run_once() == 1
    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED
    assert len(db.events("payments.payment.succeeded.v1")) == 1 and gateway.charge_count("k1") == 1
    assert await resolver.run_once() == 0  # ya no hay UNKNOWN
    assert len(db.events("payments.payment.succeeded.v1")) == 1


@pytest.mark.asyncio
async def test_un_unknown_rechazado_pasa_a_failed_y_publica_el_fallo(clock):
    """GIVEN un UNKNOWN que la pasarela rechazó WHEN corre el job THEN pasa a FAILED y publica payments.payment.failed.v1"""
    db = InMemoryDb()
    resolver, _, payment = await unknown_payment(db, clock, timeout_resolves_to="failed")
    assert await resolver.run_once() == 1
    assert db.payments[payment.payment_id].status == PaymentStatus.FAILED
    assert len(db.events("payments.payment.failed.v1")) == 1 and db.events("payments.payment.succeeded.v1") == []


@pytest.mark.asyncio
async def test_si_la_pasarela_todavia_no_sabe_el_pago_sigue_unknown(clock):
    """GIVEN una pasarela cuyo lookup no conoce la clave WHEN corre el job THEN el pago sigue UNKNOWN y no hay eventos"""
    db = InMemoryDb()
    resolver, gateway, payment = await unknown_payment(db, clock)
    gateway.charges.clear()
    assert await resolver.run_once() == 0
    assert db.payments[payment.payment_id].status == PaymentStatus.UNKNOWN and db.outbox == []


@pytest.mark.asyncio
async def test_run_forever_sondea_y_se_detiene(clock):
    """GIVEN el job en bucle (intervalo 0,05 s) WHEN hay un UNKNOWN y se pide detener THEN lo resuelve y termina"""
    import asyncio

    db = InMemoryDb()
    resolver, _, payment = await unknown_payment(db, clock)
    stop = asyncio.Event()
    task = asyncio.create_task(resolver.run_forever(stop, interval=0.05))
    for _ in range(40):
        if db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED

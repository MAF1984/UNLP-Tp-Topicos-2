"""Tarea 8.10 sobre PostgreSQL: el retomado de refunds PENDING es seguro bajo concurrencia (bloqueo de la fila)."""

import asyncio
import uuid

import pytest

from payments_app.domain.money import Money
from payments_app.domain.payment import Payment, PaymentStatus
from payments_app.domain.refund import Refund
from tests.payments.support_payments import SECRET, scalar_sql


@pytest.mark.asyncio
async def test_dos_resolvers_en_paralelo_aplican_el_resultado_una_sola_vez(engine, clock):
    """
    GIVEN un pago SUCCEEDED y su refund PENDING vencido, y una pasarela lenta
    WHEN dos instancias retoman los refunds pendientes a la vez
    THEN el resultado se aplica una sola vez: un evento refund.completed, el pago REFUNDED y el refund COMPLETED
    """
    from payments_app.application.refund_service import RefundService
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway
    from payments_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    uow = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    gateway = MockPaymentGateway(secret=SECRET)
    await gateway.charge(idempotency_key="k1", amount_minor=4600, currency="ARS")
    payment = Payment.create(uuid.uuid4(), Money(4600, "ARS"), "k1", "h")
    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=payment.payment_id)
    async with uow() as tx:
        await tx.payments.add_if_absent(payment)
        stored = await tx.payments.get(payment.payment_id)
        stored.transition_to(PaymentStatus.SUCCEEDED, gateway_ref="gw-1")
        await tx.payments.save(stored, expected_version=1)
        await tx.refunds.add(refund)
    clock.advance(minutes=5)

    original = gateway.refund

    async def slow(**kwargs):
        await asyncio.sleep(0.1)
        return await original(**kwargs)

    gateway.refund = slow
    first = RefundService(uow, gateway, clock, timeout_s=1, resume_after_s=30)
    second = RefundService(uow, gateway, clock, timeout_s=1, resume_after_s=30)

    resumed = await asyncio.gather(first.resume_pending(), second.resume_pending())

    assert sum(resumed) == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.completed.v1'") == 1
    assert await scalar_sql(engine, "SELECT status FROM payment") == "REFUNDED"
    assert await scalar_sql(engine, "SELECT status FROM refund") == "COMPLETED"
    assert gateway.refund_count(str(refund.refund_id)) == 1


@pytest.mark.asyncio
async def test_dos_refunds_distintos_en_paralelo_para_el_mismo_pago_dan_uno_solo(engine, clock):
    """
    GIVEN un pago SUCCEEDED y dos solicitudes de reembolso con refund_id y message_id distintos que llegan a la vez
    WHEN se procesan en paralelo (con una pasarela lenta)
    THEN queda un solo refund activo (índice único parcial): la pasarela reembolsa una vez, hay un refund.completed y
         el otro refund queda FAILED con REFUND_ALREADY_REQUESTED
    """
    from payments_app.application.refund_service import RefundService
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway
    from payments_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    uow = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    gateway = MockPaymentGateway(secret=SECRET)
    await gateway.charge(idempotency_key="k1", amount_minor=4600, currency="ARS")
    payment = Payment.create(uuid.uuid4(), Money(4600, "ARS"), "k1", "h")
    async with uow() as tx:
        await tx.payments.add_if_absent(payment)
        stored = await tx.payments.get(payment.payment_id)
        stored.transition_to(PaymentStatus.SUCCEEDED, gateway_ref="gw-1")
        await tx.payments.save(stored, expected_version=1)

    calls = []
    original = gateway.refund

    async def slow(**kwargs):
        calls.append(kwargs["refund_id"])
        await asyncio.sleep(0.1)
        return await original(**kwargs)

    gateway.refund = slow
    service = RefundService(uow, gateway, clock, timeout_s=1)

    def message(refund_id):
        return {"message_id": str(uuid.uuid4()), "payload": {"payment_id": str(payment.payment_id), "refund_id": str(refund_id)}}

    results = await asyncio.gather(*[service.process(message(uuid.uuid4())) for _ in range(2)])

    assert results == [True, True]
    assert len(calls) == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM refund WHERE status <> 'FAILED'") == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM refund WHERE status = 'FAILED' AND reason = 'REFUND_ALREADY_REQUESTED'") == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.completed.v1'") == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.failed.v1'") == 1
    assert await scalar_sql(engine, "SELECT status FROM payment") == "REFUNDED"

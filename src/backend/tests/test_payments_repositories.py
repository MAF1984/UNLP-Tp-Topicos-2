"""Adaptadores PostgreSQL de Payments: repositorios, Outbox/inbox y UnitOfWork (contratos compartidos con los fakes)."""

import uuid

import pytest

from app.domain.errors import StaleVersion
from app.domain.money import Money
from app.domain.payment import Payment, PaymentStatus
from app.domain.refund import Refund, RefundStatus
from tests.contract_outbox import check_envelope_and_lifecycle, check_rejects_unversioned_events
from tests.fakes_payments import FakeUnitOfWork, InMemoryDb
from tests.support_payments import only_payments

pytestmark = only_payments


@pytest.fixture
def pg_uow(engine, clock):
    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


def make_payment(key=None) -> Payment:
    return Payment.create(order_id=uuid.uuid4(), amount=Money(4600, "ARS"), idempotency_key=key or str(uuid.uuid4()),
                          request_hash="h")


@pytest.mark.asyncio
async def test_payment_repository_inserta_una_sola_vez_por_clave_y_aplica_lock_optimista(pg_uow):
    """
    GIVEN un pago insertado con la clave K
    WHEN se inserta otro con K, se lee por id y por clave, y se guarda con una versión vieja
    THEN add_if_absent devuelve False la segunda vez, las lecturas coinciden y la versión vieja lanza StaleVersion
    """
    payment = make_payment("k-1")
    async with pg_uow() as uow:
        assert await uow.payments.add_if_absent(payment) is True
        assert await uow.payments.add_if_absent(make_payment("k-1")) is False
    async with pg_uow() as uow:
        loaded = await uow.payments.get(payment.payment_id)
        assert (await uow.payments.get_by_key("k-1")).payment_id == payment.payment_id
        assert await uow.payments.get(uuid.uuid4()) is None and await uow.payments.get_by_key("no") is None
        assert (loaded.status, loaded.version, loaded.amount) == (PaymentStatus.PENDING, 1, Money(4600, "ARS"))
        loaded.transition_to(PaymentStatus.UNKNOWN)
        await uow.payments.save(loaded, expected_version=1)
        assert [p.payment_id for p in await uow.payments.list_unknown(10)] == [payment.payment_id]
    with pytest.raises(StaleVersion):
        async with pg_uow() as uow:
            await uow.payments.save(loaded, expected_version=1)


@pytest.mark.asyncio
async def test_refund_y_webhook_repositories_deduplican(pg_uow, clock):
    """
    GIVEN un refund y un event_id registrados
    WHEN se repiten
    THEN add devuelve False (ON CONFLICT DO NOTHING), register devuelve False y el refund se puede resolver y releer
    """
    refund = Refund.request(refund_id=uuid.uuid4(), payment_id=uuid.uuid4())
    async with pg_uow() as uow:
        assert await uow.refunds.add(refund) is True
        assert await uow.refunds.add(refund) is False
        assert await uow.webhooks.register("evt-1", clock.now()) is True
        assert await uow.webhooks.register("evt-1", clock.now()) is False
    async with pg_uow() as uow:
        await uow.refunds.save(refund.fail("PAYMENT_NOT_FOUND"))
    async with pg_uow() as uow:
        stored = await uow.refunds.get(refund.refund_id)
        assert (stored.status, stored.reason) == (RefundStatus.FAILED, "PAYMENT_NOT_FOUND")
        assert await uow.refunds.get(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_el_outbox_de_payments_cumple_el_contrato_de_d9(pg_uow, clock):
    """GIVEN el Outbox PostgreSQL de Payments WHEN se recorre el ciclo de vida THEN cumple el contrato compartido"""
    await check_envelope_and_lifecycle(pg_uow, clock)
    await check_rejects_unversioned_events(pg_uow)


@pytest.mark.asyncio
async def test_el_fake_de_payments_cumple_el_mismo_contrato(clock):
    """GIVEN el Outbox en memoria de Payments WHEN se recorre el ciclo de vida THEN cumple el mismo contrato"""
    db = InMemoryDb()
    await check_envelope_and_lifecycle(lambda: FakeUnitOfWork(db, clock), clock)


@pytest.mark.asyncio
async def test_el_inbox_de_payments_deduplica_dentro_de_la_transaccion(pg_uow):
    """GIVEN un message_id procesado WHEN llega de nuevo THEN es duplicado; tras un rollback se puede reprocesar"""
    message = str(uuid.uuid4())
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(message, "payments") is True
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(message, "payments") is False
    other = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        async with pg_uow() as uow:
            assert await uow.inbox.first_time(other, "payments") is True
            raise RuntimeError("el efecto falló")
    async with pg_uow() as uow:
        assert await uow.inbox.first_time(other, "payments") is True

"""Tareas 8.6 y 8.7 (casos de uso): crear y consultar pagos con la pasarela mock y publicación por Outbox."""

import uuid

import pytest

from payments_app.domain.errors import IdempotencyKeyReused, PaymentNotFound
from payments_app.domain.payment import PaymentStatus
from tests.payments.fakes_payments import FakeUnitOfWork, InMemoryDb
from tests.payments.support_payments import SECRET

S = PaymentStatus


def make_service(db, clock, *, timeout_s=0.1, **gateway_kwargs):
    from payments_app.application.payment_service import PaymentService
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    gateway = MockPaymentGateway(secret=SECRET, **gateway_kwargs)
    return PaymentService(lambda: FakeUnitOfWork(db, clock), gateway, clock, timeout_s=timeout_s), gateway


async def create(service, key="k1", amount=4600, order=None):
    return await service.create_payment(
        order_id=order or uuid.uuid4(), amount_minor=amount, currency="ARS", idempotency_key=key
    )


@pytest.mark.asyncio
async def test_mock_en_exito_crea_201_succeeded_y_publica_el_evento(clock):
    """
    GIVEN el mock en éxito
    WHEN se crea un pago
    THEN responde 201 con el pago SUCCEEDED y se registra payments.payment.succeeded.v1 con sus datos en el Outbox
    """
    db = InMemoryDb()
    service, gateway = make_service(db, clock, behavior="success")
    order = uuid.uuid4()

    outcome = await create(service, order=order)

    assert (outcome.status_code, outcome.payment.status) == (201, S.SUCCEEDED)
    (event,) = db.events("payments.payment.succeeded.v1")
    assert event["payment_id"] == str(outcome.payment.payment_id) and event["order_id"] == str(order)
    assert (event["amount_minor"], event["currency"], event["gateway_ref"]) == (4600, "ARS", outcome.payment.gateway_ref)
    assert db.events("payments.payment.failed.v1") == [] and gateway.charge_count("k1") == 1


@pytest.mark.asyncio
async def test_mock_en_rechazo_crea_201_failed_y_publica_el_evento(clock):
    """GIVEN el mock en rechazo WHEN se crea un pago THEN responde 201 FAILED y publica payments.payment.failed.v1"""
    db = InMemoryDb()
    service, _ = make_service(db, clock, behavior="reject")
    outcome = await create(service)
    assert (outcome.status_code, outcome.payment.status) == (201, S.FAILED)
    assert len(db.events("payments.payment.failed.v1")) == 1 and db.events("payments.payment.succeeded.v1") == []


@pytest.mark.asyncio
async def test_confirmacion_tardia_deja_el_pago_pending_sin_eventos(clock):
    """GIVEN el mock en late_confirmation WHEN se crea un pago THEN responde 201 PENDING y no hay eventos todavía"""
    db = InMemoryDb()
    service, _ = make_service(db, clock, behavior="late_confirmation", late_delay_s=60)
    outcome = await create(service)
    assert (outcome.status_code, outcome.payment.status) == (201, S.PENDING) and db.outbox == []


@pytest.mark.asyncio
async def test_timeout_de_la_pasarela_deja_unknown_responde_202_y_no_asume_fallo(clock):
    """
    GIVEN el mock en timeout y un plazo de 0,05 s
    WHEN se crea un pago
    THEN responde 202 con el pago UNKNOWN, sin eventos, y la pasarela registró un único cobro
    """
    db = InMemoryDb()
    service, gateway = make_service(db, clock, timeout_s=0.05, behavior="timeout")
    outcome = await create(service)
    assert (outcome.status_code, outcome.payment.status) == (202, S.UNKNOWN)
    assert db.outbox == [] and gateway.charge_count("k1") == 1


@pytest.mark.asyncio
async def test_un_error_inesperado_de_la_pasarela_tambien_deja_unknown(clock):
    """GIVEN una pasarela que lanza un error de red WHEN se crea un pago THEN queda UNKNOWN (nunca se asume el fallo)"""
    db = InMemoryDb()
    service, gateway = make_service(db, clock)

    async def broken(**kwargs):
        raise ConnectionError("reset")

    gateway.charge = broken
    outcome = await create(service)
    assert (outcome.status_code, outcome.payment.status) == (202, S.UNKNOWN) and db.outbox == []


@pytest.mark.asyncio
async def test_repetir_la_clave_devuelve_200_con_el_mismo_pago_sin_cobrar_otra_vez(clock):
    """
    GIVEN un pago creado con la clave K
    WHEN se repite la solicitud con la misma clave y payload
    THEN responde 200 con el mismo payment_id y la pasarela sigue con un solo cobro y un solo evento
    """
    db = InMemoryDb()
    service, gateway = make_service(db, clock)
    order = uuid.uuid4()
    first, second = await create(service, order=order), await create(service, order=order)
    assert (second.status_code, second.payment.payment_id) == (200, first.payment.payment_id)
    assert gateway.charge_count("k1") == 1 and len(db.events("payments.payment.succeeded.v1")) == 1


@pytest.mark.asyncio
async def test_misma_clave_con_otro_importe_es_idempotency_key_reused(clock):
    """GIVEN la clave K usada con 4600 WHEN se envía K con 9999 THEN IdempotencyKeyReused y no se cobra otra vez"""
    db = InMemoryDb()
    service, gateway = make_service(db, clock)
    order = uuid.uuid4()
    await create(service, order=order)
    with pytest.raises(IdempotencyKeyReused):
        await create(service, order=order, amount=9999)
    assert gateway.charge_count("k1") == 1


@pytest.mark.asyncio
async def test_la_llamada_a_la_pasarela_ocurre_fuera_de_toda_transaccion(clock):
    """
    GIVEN una pasarela que inspecciona el estado de la base al ser llamada
    WHEN se crea un pago
    THEN no hay transacciones abiertas durante el cobro y el pago PENDING ya estaba persistido
    """
    db = InMemoryDb()
    service, gateway = make_service(db, clock)
    seen = {}
    original = gateway.charge

    async def spy(**kwargs):
        seen["open"] = db.transactions_open
        seen["persisted"] = [p.status for p in db.payments.values()]
        return await original(**kwargs)

    gateway.charge = spy
    await create(service)
    assert seen == {"open": 0, "persisted": [S.PENDING]}


@pytest.mark.asyncio
async def test_consultar_un_pago(clock):
    """GIVEN un pago creado WHEN se consulta por id y por un id inexistente THEN devuelve el pago o PaymentNotFound"""
    db = InMemoryDb()
    service, _ = make_service(db, clock)
    created = await create(service)
    assert (await service.get_payment(created.payment.payment_id)).payment_id == created.payment.payment_id
    with pytest.raises(PaymentNotFound):
        await service.get_payment(uuid.uuid4())

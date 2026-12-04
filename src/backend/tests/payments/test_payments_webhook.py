"""Tarea 8.9 (caso de uso): confirmaciones firmadas de la pasarela (HMAC-SHA256, ventana de ±5 min, deduplicación)."""

import asyncio
import uuid
from datetime import timedelta

import pytest

from payments_app.domain.errors import InvalidSignature
from payments_app.domain.payment import PaymentStatus
from tests.payments.fakes_payments import FakeUnitOfWork, InMemoryDb
from tests.payments.support_payments import SECRET, webhook


def build(db, clock, **gateway_kwargs):
    from payments_app.application.payment_service import PaymentService
    from payments_app.application.webhook_service import WebhookService
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    uow = lambda: FakeUnitOfWork(db, clock)  # noqa: E731
    gateway_kwargs.setdefault("behavior", "late_confirmation")
    gateway_kwargs.setdefault("late_delay_s", 3600)
    gateway = MockPaymentGateway(secret=SECRET, clock=clock, **gateway_kwargs)
    payments = PaymentService(uow, gateway, clock, timeout_s=0.1)
    webhooks = WebhookService(uow, clock, secret=SECRET)
    return payments, webhooks, gateway


async def pending(payments, key="k1"):
    outcome = await payments.create_payment(order_id=uuid.uuid4(), amount_minor=4600, currency="ARS", idempotency_key=key)
    assert outcome.payment.status == PaymentStatus.PENDING
    return outcome.payment


@pytest.mark.asyncio
async def test_una_firma_valida_confirma_el_pago_y_publica_un_evento(clock):
    """
    GIVEN un pago PENDING y un webhook payment.succeeded con firma válida
    WHEN se procesa
    THEN el pago pasa a SUCCEEDED y se publica un solo payments.payment.succeeded.v1
    """
    from payments_app.application.webhook_service import WebhookResult

    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock)
    payment = await pending(payments)
    body, headers = webhook(clock, "evt-1", "k1")

    result = await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"])

    assert result == WebhookResult.PROCESSED
    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED
    assert len(db.events("payments.payment.succeeded.v1")) == 1


@pytest.mark.asyncio
async def test_un_webhook_de_fallo_lleva_el_pago_a_failed(clock):
    """GIVEN un pago PENDING WHEN llega payment.failed firmado THEN pasa a FAILED y publica payments.payment.failed.v1"""
    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock)
    payment = await pending(payments)
    body, headers = webhook(clock, "evt-1", "k1", "payment.failed")
    await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"])
    assert db.payments[payment.payment_id].status == PaymentStatus.FAILED
    assert len(db.events("payments.payment.failed.v1")) == 1


@pytest.mark.asyncio
async def test_firma_invalida_o_cuerpo_alterado_responde_sin_efecto(clock):
    """
    GIVEN un webhook con firma de otro secreto, y otro con el cuerpo alterado después de firmar
    WHEN se procesan
    THEN ambos lanzan InvalidSignature y ningún pago cambia ni se publica nada
    """
    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock)
    payment = await pending(payments)
    body, headers = webhook(clock, "evt-1", "k1", secret="otro-secreto")
    with pytest.raises(InvalidSignature):
        await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"])
    body, headers = webhook(clock, "evt-2", "k1")
    with pytest.raises(InvalidSignature):
        await webhooks.handle(body.replace(b"succeeded", b"failed"), headers["X-Signature"], headers["X-Timestamp"])
    assert db.payments[payment.payment_id].status == PaymentStatus.PENDING and db.outbox == []
    assert db.webhooks == set()  # un webhook rechazado ni siquiera consume su event_id


@pytest.mark.asyncio
@pytest.mark.parametrize(("offset", "accepted"), [(timedelta(minutes=-4), True), (timedelta(minutes=-6), False),
                                                  (timedelta(minutes=4), True), (timedelta(minutes=6), False)])
async def test_la_marca_de_tiempo_debe_estar_en_la_ventana_de_5_minutos(clock, offset, accepted):
    """
    GIVEN un webhook correctamente firmado con una marca de tiempo desplazada {offset} del reloj
    WHEN se procesa
    THEN dentro de ±5 min se acepta y fuera de la ventana se rechaza con InvalidSignature
    """
    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock)
    await pending(payments)
    body, headers = webhook(clock, "evt-1", "k1", timestamp=clock.now() + offset)
    if accepted:
        await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"])
        assert len(db.events("payments.payment.succeeded.v1")) == 1
    else:
        with pytest.raises(InvalidSignature):
            await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"])
        assert db.outbox == []


@pytest.mark.asyncio
async def test_el_mismo_event_id_5_veces_produce_un_solo_cambio(clock):
    """
    GIVEN un webhook ya procesado
    WHEN la misma confirmación llega 5 veces
    THEN el estado cambia una sola vez y se publica un solo evento (las otras 4 son DUPLICATE)
    """
    from payments_app.application.webhook_service import WebhookResult

    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock)
    await pending(payments)
    body, headers = webhook(clock, "evt-1", "k1")
    results = [await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"]) for _ in range(5)]
    assert results == [WebhookResult.PROCESSED] + [WebhookResult.DUPLICATE] * 4
    assert len(db.events("payments.payment.succeeded.v1")) == 1


@pytest.mark.asyncio
async def test_un_pago_ya_final_o_una_referencia_desconocida_no_cambian_nada(clock):
    """
    GIVEN un pago ya SUCCEEDED y un webhook de otra referencia que no existe
    WHEN llegan confirmaciones nuevas (event_id distintos)
    THEN se ignoran (IGNORED) sin eventos adicionales
    """
    from payments_app.application.webhook_service import WebhookResult

    db = InMemoryDb()
    payments, webhooks, _ = build(db, clock, behavior="success")
    outcome = await payments.create_payment(order_id=uuid.uuid4(), amount_minor=4600, currency="ARS", idempotency_key="k1")
    assert outcome.payment.status == PaymentStatus.SUCCEEDED and len(db.outbox) == 1
    for event_id, ref, kind in [("e1", "k1", "payment.failed"), ("e2", "no-existe", "payment.succeeded")]:
        body, headers = webhook(clock, event_id, ref, kind)
        assert await webhooks.handle(body, headers["X-Signature"], headers["X-Timestamp"]) == WebhookResult.IGNORED
    assert db.payments[outcome.payment.payment_id].status == PaymentStatus.SUCCEEDED and len(db.outbox) == 1


@pytest.mark.asyncio
async def test_la_confirmacion_tardia_del_mock_entra_por_el_mismo_caso_de_uso(clock):
    """
    GIVEN el mock en late_confirmation (0,05 s) conectado al WebhookService
    WHEN se crea el pago y pasa la demora
    THEN el pago pasa de PENDING a SUCCEEDED por el mismo caso de uso (firma incluida) y se publica un solo evento
    """
    db = InMemoryDb()
    payments, webhooks, gateway = build(db, clock, late_delay_s=0.05)
    gateway.webhook_sink = webhooks.handle
    payment = await pending(payments)

    for _ in range(40):
        if db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED:
            break
        await asyncio.sleep(0.05)

    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED
    assert len(db.events("payments.payment.succeeded.v1")) == 1 and gateway.charge_count("k1") == 1

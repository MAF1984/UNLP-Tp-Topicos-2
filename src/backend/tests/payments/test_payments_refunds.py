"""Tarea 8.10: consumidor de payments.refund.requested.v1 en tres pasos (D7): transacción corta 1 (inbox + refund
PENDING), llamada a la pasarela fuera de transacción e idempotente por refund_id, y transacción corta 2 (resultado + Outbox).
Un refund PENDING que quedó a medio camino se retoma y reintenta con el mismo refund_id."""

import asyncio
import logging
import uuid

import pytest

from payments_app.application.ports import RefundResult
from payments_app.domain.payment import PaymentStatus
from payments_app.domain.refund import RefundStatus
from tests.payments.fakes_payments import FakeEventPublisher, FakeUnitOfWork, InMemoryDb
from tests.payments.support_payments import SECRET


def build(db, clock, behavior="success", resume_after_s=30.0):
    from payments_app.application.payment_service import PaymentService
    from payments_app.application.refund_service import RefundService
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    uow = lambda: FakeUnitOfWork(db, clock)  # noqa: E731
    gateway = MockPaymentGateway(secret=SECRET, behavior=behavior)
    refunds = RefundService(uow, gateway, clock, timeout_s=0.1, resume_after_s=resume_after_s)
    return PaymentService(uow, gateway, clock, timeout_s=0.1), refunds, gateway, uow


def request(payment_id, refund_id=None, message_id=None):
    return {
        "message_id": message_id or str(uuid.uuid4()), "type": "payments.refund.requested.v1", "version": 1,
        "occurred_at": "2026-11-23T12:00:00+00:00", "trace_id": "t", "aggregate_id": str(payment_id),
        "payload": {"payment_id": str(payment_id), "refund_id": str(refund_id or uuid.uuid4())},
    }


async def paid(payments, key="k1"):
    outcome = await payments.create_payment(order_id=uuid.uuid4(), amount_minor=4600, currency="ARS", idempotency_key=key)
    return outcome.payment


def break_gateway(gateway):
    """Deja la pasarela caída y devuelve la implementación sana para restaurarla después."""
    healthy = gateway.refund

    async def down(**kwargs):
        raise ConnectionError("pasarela caída")

    gateway.refund = down
    return healthy


@pytest.mark.asyncio
async def test_reembolsa_un_pago_exitoso_una_vez_y_publica_completed(clock):
    """
    GIVEN un pago SUCCEEDED
    WHEN llega payments.refund.requested.v1 con su payment_id y un refund_id
    THEN la pasarela recibe un único reembolso con ese refund_id, el pago pasa a REFUNDED y se publica refund.completed
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()

    assert await refunds.process(request(payment.payment_id, refund_id)) is True

    assert gateway.refund_count(str(refund_id)) == 1
    assert db.payments[payment.payment_id].status == PaymentStatus.REFUNDED
    assert db.refunds[refund_id].status == RefundStatus.COMPLETED
    assert db.events("payments.refund.completed.v1") == [{"payment_id": str(payment.payment_id), "refund_id": str(refund_id)}]


@pytest.mark.asyncio
async def test_paso_1_registra_inbox_y_refund_pending_y_la_pasarela_se_llama_fuera_de_transaccion(clock):
    """
    GIVEN una pasarela que inspecciona el estado de la base cuando se la llama
    WHEN se procesa el mensaje
    THEN no hay transacciones abiertas, el inbox y el refund PENDING ya estaban confirmados y recién después se guarda el resultado
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    message = request(payment.payment_id)
    seen = {}
    original = gateway.refund

    async def spy(**kwargs):
        seen["open"] = db.transactions_open
        seen["inbox"] = {m for m, _ in db.inbox}
        seen["refund"] = [r.status for r in db.refunds.values()]
        seen["events"] = len(db.events("payments.refund.completed.v1"))
        return await original(**kwargs)

    gateway.refund = spy
    await refunds.process(message)

    assert seen == {"open": 0, "inbox": {message["message_id"]}, "refund": [RefundStatus.PENDING], "events": 0}
    assert len(db.events("payments.refund.completed.v1")) == 1


@pytest.mark.asyncio
async def test_el_mismo_mensaje_entregado_3_veces_reembolsa_una_sola_vez(clock):
    """
    GIVEN un mensaje ya procesado
    WHEN el broker lo entrega 3 veces más
    THEN la pasarela no recibe reembolsos adicionales ni se publican resultados adicionales
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    message = request(payment.payment_id)
    results = [await refunds.process(message) for _ in range(4)]
    assert results == [True, False, False, False]
    assert gateway.refund_count(message["payload"]["refund_id"]) == 1 and len(db.events("payments.refund.completed.v1")) == 1


@pytest.mark.asyncio
async def test_mismo_refund_id_con_otro_message_id_no_reembolsa_dos_veces(clock):
    """
    GIVEN un refund_id ya procesado
    WHEN llega otro mensaje con distinto message_id y el mismo refund_id
    THEN no hay un segundo reembolso ni un segundo evento
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    await refunds.process(request(payment.payment_id, refund_id))
    assert await refunds.process(request(payment.payment_id, refund_id)) is False
    assert gateway.refund_count(str(refund_id)) == 1
    assert len(db.events("payments.refund.completed.v1")) == 1 and len(db.refunds) == 1


@pytest.mark.asyncio
async def test_un_pago_no_exitoso_falla_con_payment_not_succeeded_sin_llamar_a_la_pasarela(clock):
    """GIVEN un pago FAILED WHEN se pide su reembolso THEN no se invoca a la pasarela y se publica refund.failed PAYMENT_NOT_SUCCEEDED"""
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock, behavior="reject")
    payment = await paid(payments)
    refund_id = uuid.uuid4()

    await refunds.process(request(payment.payment_id, refund_id))

    assert gateway.refund_count(str(refund_id)) == 0
    assert db.refunds[refund_id].status == RefundStatus.FAILED
    assert db.events("payments.refund.failed.v1") == [
        {"payment_id": str(payment.payment_id), "refund_id": str(refund_id), "reason": "PAYMENT_NOT_SUCCEEDED"}
    ]


@pytest.mark.asyncio
async def test_un_pago_inexistente_falla_con_payment_not_found(clock):
    """GIVEN un payment_id desconocido WHEN se pide el reembolso THEN refund.failed con PAYMENT_NOT_FOUND y sin pasarela"""
    db = InMemoryDb()
    _, refunds, gateway, _ = build(db, clock)
    refund_id = uuid.uuid4()
    await refunds.process(request(uuid.uuid4(), refund_id))
    assert gateway.refund_count(str(refund_id)) == 0
    assert db.events("payments.refund.failed.v1")[0]["reason"] == "PAYMENT_NOT_FOUND"


@pytest.mark.asyncio
async def test_un_pago_ya_reembolsado_no_se_reembolsa_otra_vez(clock):
    """GIVEN un pago ya REFUNDED WHEN llega otro refund_id para él THEN refund.failed PAYMENT_NOT_SUCCEEDED, sin llamar a la pasarela"""
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    await refunds.process(request(payment.payment_id))
    second = uuid.uuid4()
    await refunds.process(request(payment.payment_id, second))
    assert gateway.refund_count(str(second)) == 0
    assert db.events("payments.refund.failed.v1")[0]["reason"] == "PAYMENT_NOT_SUCCEEDED"


@pytest.mark.asyncio
async def test_si_la_pasarela_rechaza_el_reembolso_se_publica_failed_y_el_pago_sigue_succeeded(clock):
    """GIVEN una pasarela que rechaza el reembolso WHEN se procesa THEN refund FAILED con el motivo y el pago sigue SUCCEEDED"""
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)

    async def decline(**kwargs):
        return RefundResult(success=False, reason="GATEWAY_REJECTED")

    gateway.refund = decline
    refund_id = uuid.uuid4()
    await refunds.process(request(payment.payment_id, refund_id))
    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED
    assert db.refunds[refund_id].status == RefundStatus.FAILED
    assert db.events("payments.refund.failed.v1")[0]["reason"] == "GATEWAY_REJECTED"


@pytest.mark.asyncio
async def test_si_la_pasarela_cae_el_refund_queda_pending_y_se_retoma_con_el_mismo_refund_id(clock):
    """
    GIVEN una pasarela caída cuando llega el mensaje
    WHEN el mensaje se procesa, la pasarela se recupera y pasa el tiempo de gracia
    THEN el refund queda PENDING sin eventos; luego se retoma con el MISMO refund_id y termina COMPLETED, un solo reembolso y un solo evento
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    healthy = break_gateway(gateway)

    assert await refunds.process(request(payment.payment_id, refund_id)) is True
    assert db.refunds[refund_id].status == RefundStatus.PENDING and db.events("payments.refund.completed.v1") == []
    assert db.payments[payment.payment_id].status == PaymentStatus.SUCCEEDED

    gateway.refund = healthy
    assert await refunds.resume_pending() == 0  # todavía dentro del tiempo de gracia: puede estar en vuelo
    clock.advance(seconds=31)
    assert await refunds.resume_pending() == 1

    assert db.refunds[refund_id].status == RefundStatus.COMPLETED
    assert db.payments[payment.payment_id].status == PaymentStatus.REFUNDED
    assert gateway.refund_count(str(refund_id)) == 1 and len(db.events("payments.refund.completed.v1")) == 1
    assert await refunds.resume_pending() == 0


@pytest.mark.asyncio
async def test_si_la_pasarela_reembolso_pero_se_perdio_la_respuesta_el_reintento_no_duplica(clock):
    """
    GIVEN un reembolso que la pasarela ejecutó pero cuya respuesta se perdió (el proceso cayó antes de guardar el resultado)
    WHEN se retoma el refund PENDING
    THEN se vuelve a llamar con el mismo refund_id, la pasarela sigue con un único reembolso y el resultado queda registrado una vez
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    real = gateway.refund
    calls = []

    async def lost_response(**kwargs):
        calls.append(kwargs["refund_id"])
        result = await real(**kwargs)  # la pasarela sí reembolsó
        if len(calls) == 1:
            raise TimeoutError("se perdió la respuesta")
        return result

    gateway.refund = lost_response
    await refunds.process(request(payment.payment_id, refund_id))
    assert db.refunds[refund_id].status == RefundStatus.PENDING
    clock.advance(minutes=1)
    assert await refunds.resume_pending() == 1

    assert calls == [str(refund_id)] * 2 and gateway.refund_count(str(refund_id)) == 1
    assert db.refunds[refund_id].status == RefundStatus.COMPLETED and len(db.events("payments.refund.completed.v1")) == 1


@pytest.mark.asyncio
async def test_resume_pending_ignora_los_refunds_ya_resueltos(clock):
    """GIVEN refunds COMPLETED y FAILED WHEN corre resume_pending THEN no los toca ni vuelve a publicar"""
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    await refunds.process(request(payment.payment_id))
    await refunds.process(request(uuid.uuid4()))  # PAYMENT_NOT_FOUND
    clock.advance(minutes=5)
    assert await refunds.resume_pending() == 0 and len(db.events("payments.refund.completed.v1")) == 1


@pytest.mark.asyncio
async def test_run_forever_retoma_refunds_pendientes_y_se_detiene(clock):
    """GIVEN el job de reintento en bucle (0,05 s) WHEN hay un refund PENDING vencido y se pide detener THEN lo completa y termina"""
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    healthy = break_gateway(gateway)
    await refunds.process(request(payment.payment_id, refund_id))
    gateway.refund = healthy
    clock.advance(minutes=1)

    stop = asyncio.Event()
    task = asyncio.create_task(refunds.run_forever(stop, interval=0.05))
    for _ in range(40):
        if db.refunds[refund_id].status == RefundStatus.COMPLETED:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert db.refunds[refund_id].status == RefundStatus.COMPLETED


@pytest.mark.asyncio
async def test_si_el_servicio_cae_antes_de_publicar_el_resultado_sale_desde_el_registro_pendiente(clock):
    """
    GIVEN un reembolso resuelto cuyo evento todavía no se publicó (el servicio se cayó)
    WHEN el relay corre después de reiniciar
    THEN publica payments.refund.completed.v1 desde el Outbox
    """
    from payments_app.application.outbox_relay import OutboxRelay

    db = InMemoryDb()
    payments, refunds, _, uow = build(db, clock)
    payment = await paid(payments)
    await refunds.process(request(payment.payment_id))

    publisher = FakeEventPublisher()
    await OutboxRelay(uow, publisher, clock).run_once()
    assert {m.type for m in publisher.published} == {"payments.payment.succeeded.v1", "payments.refund.completed.v1"}


# ---------------------------------------------------------------- backoff con techo y alerta (decisión de seguimiento)
@pytest.mark.asyncio
async def test_los_reintentos_siguen_un_backoff_exponencial_con_techo_de_5_minutos(clock):
    """
    GIVEN una pasarela que no responde nunca
    WHEN cada intento falla y se espera exactamente lo programado
    THEN el siguiente intento se programa a 30, 60, 120, 240 y luego 300 s (techo), y antes de tiempo no se reintenta
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    break_gateway(gateway)
    await refunds.process(request(payment.payment_id, refund_id))

    waits = []
    for _ in range(6):
        refund = db.refunds[refund_id]
        waits.append((refund.next_attempt_at - clock.now()).total_seconds())
        clock.advance(seconds=waits[-1] - 1)
        assert await refunds.resume_pending() == 0 and db.refunds[refund_id].attempts == refund.attempts  # aún no vence
        clock.advance(seconds=1)
        assert await refunds.resume_pending() == 0  # vence, se reintenta y la pasarela vuelve a fallar
        assert db.refunds[refund_id].attempts == refund.attempts + 1
    assert waits == [30, 60, 120, 240, 300, 300]
    assert db.refunds[refund_id].status == RefundStatus.PENDING


@pytest.mark.asyncio
async def test_pasados_10_intentos_se_loguea_un_error_con_el_refund_id_sin_marcarlo_failed(clock, caplog):
    """
    GIVEN un refund cuya pasarela falla siempre
    WHEN se acumulan 10 y luego 11 intentos fallidos
    THEN hasta el 10.º solo hay advertencias; desde el 11.º hay un log ERROR con el refund_id; el refund sigue PENDING
         (nunca FAILED, sin eventos) y cuando la pasarela vuelve, termina COMPLETED
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    refund_id = uuid.uuid4()
    healthy = break_gateway(gateway)

    def errors():
        return [r for r in caplog.records if r.levelno >= logging.ERROR and str(refund_id) in r.getMessage()]

    with caplog.at_level(logging.WARNING):
        await refunds.process(request(payment.payment_id, refund_id))  # intento 1
        for _ in range(9):  # intentos 2 a 10
            clock.advance(minutes=6)
            await refunds.resume_pending()
        assert db.refunds[refund_id].attempts == 10 and errors() == []
        clock.advance(minutes=6)
        await refunds.resume_pending()  # intento 11: supera el umbral

    assert db.refunds[refund_id].attempts == 11 and len(errors()) == 1
    assert db.refunds[refund_id].status == RefundStatus.PENDING
    assert db.events("payments.refund.failed.v1") == [] and db.events("payments.refund.completed.v1") == []

    gateway.refund = healthy
    clock.advance(minutes=6)
    assert await refunds.resume_pending() == 1
    assert db.refunds[refund_id].status == RefundStatus.COMPLETED


@pytest.mark.asyncio
async def test_un_segundo_refund_activo_del_mismo_pago_se_rechaza_sin_llamar_a_la_pasarela(clock):
    """
    GIVEN un refund PENDING en curso para un pago (la pasarela está caída)
    WHEN llega otro refund_id distinto para el mismo pago
    THEN queda registrado como FAILED con REFUND_ALREADY_REQUESTED y su evento, sin llamar a la pasarela; el primero sigue PENDING
    """
    db = InMemoryDb()
    payments, refunds, gateway, _ = build(db, clock)
    payment = await paid(payments)
    first, second = uuid.uuid4(), uuid.uuid4()
    break_gateway(gateway)
    await refunds.process(request(payment.payment_id, first))

    assert await refunds.process(request(payment.payment_id, second)) is True

    assert db.refunds[first].status == RefundStatus.PENDING
    assert db.refunds[second].status == RefundStatus.FAILED and gateway.refund_count(str(second)) == 0
    assert db.events("payments.refund.failed.v1") == [
        {"payment_id": str(payment.payment_id), "refund_id": str(second), "reason": "REFUND_ALREADY_REQUESTED"}
    ]

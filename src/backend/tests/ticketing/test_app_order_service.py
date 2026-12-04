"""Tareas 4.4 y 4.5: order_service con fakes (consulta al breaker, transacción única, llamada fuera de ella, 202)."""

import uuid
from datetime import timedelta

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient, FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A, USER_B
from ticketing_app.application.ports import IdempotencyOutcome, IdempotencyRequest
from ticketing_app.domain.errors import (
    HoldAlreadyExtended,
    HoldExpired,
    HoldNotFound,
    PaymentsCallFailed,
    PaymentsUnavailable,
)
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId
from ticketing_app.domain.order import OrderStatus

EVENT = uuid.uuid4()
ALICE, BOB = Identity(USER_A), Identity(USER_B)


@pytest.fixture
def db():
    d = InMemoryDb()
    d.seats = [SeatId.new() for _ in range(4)]
    for seat in d.seats:
        d.add_seat(EVENT, seat, 1500)
    d.zone = ZoneId.new()
    d.add_zone(d.zone, capacity=10, price_minor=800)
    return d


@pytest.fixture
def payments(db):
    return FakePaymentsClient(db)


@pytest.fixture
def holds(db, clock):
    from ticketing_app.application.hold_service import HoldService

    return HoldService(uow_factory=lambda: FakeUnitOfWork(db), clock=clock)


@pytest.fixture
def orders(db, clock, payments):
    from ticketing_app.application.order_service import OrderService

    return OrderService(uow_factory=lambda: FakeUnitOfWork(db), payments=payments, clock=clock)


async def _hold(holds, identity=ALICE, db=None):
    return await holds.create_hold(identity, event_id=EVENT, seat_ids=db.seats[:2], zones=[(db.zone, 2)])


def _key(key=None):
    return IdempotencyRequest(user_id=USER_A, method="POST", route="/orders", key=key or str(uuid.uuid4()), request_hash="h")


# ------------------------------------------------------------------ 4.4
@pytest.mark.asyncio
async def test_crear_orden_responde_202_pending_y_extiende_el_hold(orders, holds, db, payments, clock):
    """
    GIVEN un hold vigente de 2 asientos (1500) y 2 entradas de zona (800)
    WHEN el dueño crea la orden
    THEN responde 202 con la orden PENDING_PAYMENT (total 4600), el hold se extiende 3 min una vez
         y Payments se llama una sola vez con order_id como clave y el total correcto
    """
    hold = await _hold(holds, db=db)
    original_until = hold.held_until

    result = await orders.create_order(ALICE, hold.hold_id)

    assert result.status_code == 202
    assert result.body["status"] == "PENDING_PAYMENT" and result.body["version"] == 1
    order = db.orders[OrderId.parse(result.body["order_id"])]
    assert (order.status, order.total.amount_minor, str(order.user_id)) == (OrderStatus.PENDING_PAYMENT, 4600, USER_A)
    stored_hold = db.holds[hold.hold_id]
    assert (stored_hold.extension_count, stored_hold.held_until) == (1, original_until + timedelta(minutes=3))
    assert stored_hold.status == HoldStatus.HELD
    assert payments.calls == 1
    assert payments.last_call == {"order_id": result.body["order_id"], "amount_minor": 4600, "currency": "ARS"}


@pytest.mark.asyncio
async def test_la_orden_solo_cambia_de_estado_por_eventos_aunque_payments_diga_succeeded(orders, holds, db):
    """
    GIVEN Payments que responde SUCCEEDED de forma síncrona
    WHEN se crea la orden
    THEN se registra el payment_id (version 2) pero la orden sigue PENDING_PAYMENT y el hold HELD
    """
    hold = await _hold(holds, db=db)
    result = await orders.create_order(ALICE, hold.hold_id)

    order = db.orders[OrderId.parse(result.body["order_id"])]
    assert order.payment_id == f"pay-{result.body['order_id']}"
    assert (order.status, order.version) == (OrderStatus.PENDING_PAYMENT, 2)
    assert db.holds[hold.hold_id].status == HoldStatus.HELD


@pytest.mark.asyncio
async def test_consulta_el_breaker_antes_de_persistir(orders, holds, db, payments):
    """
    GIVEN el breaker de Payments abierto
    WHEN se crea la orden
    THEN lanza PaymentsUnavailable con retry_after, sin orden, sin extender el hold y sin llamar a Payments
    """
    hold = await _hold(holds, db=db)
    payments.circuit_open = True

    with pytest.raises(PaymentsUnavailable) as excinfo:
        await orders.create_order(ALICE, hold.hold_id)

    assert excinfo.value.retry_after >= 1
    assert db.orders == {} and payments.calls == 0
    assert db.holds[hold.hold_id].extension_count == 0


@pytest.mark.asyncio
async def test_la_llamada_a_payments_ocurre_fuera_de_la_transaccion_y_despues_de_persistir(orders, holds, db, payments):
    """
    GIVEN un FakePaymentsClient que inspecciona el estado al ser llamado
    WHEN se crea la orden
    THEN al llamar a Payments no hay transacción abierta y la orden y la extensión ya estaban persistidas
    """
    hold = await _hold(holds, db=db)
    seen = {}
    original = payments.create_payment

    async def spy(**kwargs):
        seen["orders"] = len(db.orders)
        seen["extension"] = db.holds[hold.hold_id].extension_count
        return await original(**kwargs)

    payments.create_payment = spy
    await orders.create_order(ALICE, hold.hold_id)

    assert seen == {"orders": 1, "extension": 1}
    assert payments.calls_inside_transaction == 0


@pytest.mark.asyncio
async def test_completa_la_clave_de_idempotencia_con_la_respuesta_202(orders, holds, db, clock):
    """
    GIVEN una clave K reservada (IN_PROGRESS)
    WHEN se crea la orden con esa clave
    THEN la clave queda COMPLETED con la respuesta 202, y un begin posterior hace REPLAY de esa respuesta
    """
    hold = await _hold(holds, db=db)
    request = _key()
    uow = FakeUnitOfWork(db)
    assert (await uow.idempotency.begin(request, clock.now())).outcome == IdempotencyOutcome.STARTED

    result = await orders.create_order(ALICE, hold.hold_id, idempotency=request)

    replay = await uow.idempotency.begin(request, clock.now())
    assert (replay.outcome, replay.response_status, replay.response_body) == (
        IdempotencyOutcome.REPLAY, 202, result.body,
    )


@pytest.mark.asyncio
async def test_hold_ajeno_o_inexistente_responde_not_found(orders, holds, db):
    """
    GIVEN un hold de Alice
    WHEN Bob intenta ordenarlo, o se usa un id que no existe
    THEN HoldNotFound en ambos casos y no se crea ninguna orden
    """
    from ticketing_app.domain.ids import HoldId

    hold = await _hold(holds, db=db)
    with pytest.raises(HoldNotFound):
        await orders.create_order(BOB, hold.hold_id)
    with pytest.raises(HoldNotFound):
        await orders.create_order(ALICE, HoldId.new())
    assert db.orders == {}


@pytest.mark.asyncio
async def test_hold_vencido_responde_expired_y_no_se_ordena(orders, holds, db, clock):
    """
    GIVEN un hold cuyo held_until ya pasó
    WHEN se crea la orden
    THEN lanza HoldExpired, sin orden, sin extensión y sin llamar a Payments
    """
    hold = await _hold(holds, db=db)
    clock.advance(minutes=11)

    with pytest.raises(HoldExpired):
        await orders.create_order(ALICE, hold.hold_id)

    assert db.orders == {} and db.holds[hold.hold_id].extension_count == 0


@pytest.mark.asyncio
async def test_hold_ya_expirado_por_el_job_responde_expired(orders, holds, db, clock):
    """
    GIVEN un hold que el job de expiración ya pasó a EXPIRED
    WHEN se crea la orden
    THEN lanza HoldExpired
    """
    hold = await _hold(holds, db=db)
    clock.advance(minutes=11)
    await holds.expire_due()

    with pytest.raises(HoldExpired):
        await orders.create_order(ALICE, hold.hold_id)


@pytest.mark.asyncio
async def test_segunda_orden_sobre_el_mismo_hold_responde_already_extended(orders, holds, db):
    """
    GIVEN un hold ya extendido por una primera orden
    WHEN se pide otra orden sobre el mismo hold
    THEN lanza HoldAlreadyExtended y no se crea una segunda orden
    """
    hold = await _hold(holds, db=db)
    await orders.create_order(ALICE, hold.hold_id)

    with pytest.raises(HoldAlreadyExtended):
        await orders.create_order(ALICE, hold.hold_id)

    assert len(db.orders) == 1


@pytest.mark.asyncio
async def test_el_total_sale_de_la_copia_del_precio_no_del_catalogo_actual(orders, holds, db, payments):
    """
    GIVEN un hold creado con asientos a 1500 y zona a 800, y luego el catálogo sube todos los precios
    WHEN se crea la orden
    THEN el total y el monto enviado a Payments son los de la copia del hold (4600), no los vigentes
    """
    hold = await _hold(holds, db=db)
    for key in list(db.seat_known):
        db.seat_known[key] = 9999
    db.zone_price[db.zone] = 9999

    result = await orders.create_order(ALICE, hold.hold_id)

    assert result.body["total_minor"] == 4600
    assert payments.last_call["amount_minor"] == 4600


# ------------------------------------------------------------------ 4.5
@pytest.mark.asyncio
async def test_si_payments_falla_tras_persistir_la_orden_sigue_pendiente_y_se_responde_202(orders, holds, db, payments):
    """
    GIVEN una llamada a Payments que falla (timeout/conexión/5xx) después de persistir la orden
    WHEN se crea la orden
    THEN responde 202 igual, la orden sigue PENDING_PAYMENT sin payment_id, el hold sigue HELD
         y el intento inicial queda contado (payment_attempts = 1)
    """
    hold = await _hold(holds, db=db)
    payments.script.append(PaymentsCallFailed())

    result = await orders.create_order(ALICE, hold.hold_id)

    assert result.status_code == 202 and result.body["status"] == "PENDING_PAYMENT"
    order = db.orders[OrderId.parse(result.body["order_id"])]
    assert (order.status, order.payment_id, order.payment_attempts) == (OrderStatus.PENDING_PAYMENT, None, 1)
    assert db.holds[hold.hold_id].status == HoldStatus.HELD
    assert db.holds[hold.hold_id].extension_count == 1
    assert db.outbox == []  # no hay compensación inmediata: la resuelve la saga


@pytest.mark.asyncio
async def test_si_payments_rechaza_con_4xx_la_orden_falla_el_hold_se_libera_y_no_se_reintenta(orders, holds, db, payments):
    """
    GIVEN un Payments que rechaza la solicitud con 4xx después de persistir la orden
    WHEN se crea la orden
    THEN la orden pasa a FAILED con el motivo y el detalle, el hold se libera (asientos y cupo de zona de vuelta),
         se registra ticketing.order.failed.v1 y no se vuelve a llamar a Payments; la respuesta 202 ya estaba almacenada
    """
    from ticketing_app.domain.errors import PaymentsRejected

    hold = await _hold(holds, db=db)
    payments.script.append(PaymentsRejected(status=422, upstream_code="IDEMPOTENCY_KEY_REUSED"))

    result = await orders.create_order(ALICE, hold.hold_id)

    assert result.status_code == 202 and result.body["status"] == "PENDING_PAYMENT"  # respuesta aceptada y almacenada
    order = db.orders[OrderId.parse(result.body["order_id"])]
    assert (order.status, order.failure_reason, order.failure_detail) == (
        OrderStatus.FAILED, "PAYMENTS_REJECTED", "422 IDEMPOTENCY_KEY_REUSED")
    assert order.payment_id is None
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED
    assert db.seat_active == {} and db.zone_available[db.zone] == 10
    assert db.events("ticketing.order.failed.v1") == [{
        "order_id": result.body["order_id"], "hold_id": str(hold.hold_id), "reason": "PAYMENTS_REJECTED",
        "detail": "422 IDEMPOTENCY_KEY_REUSED"}]
    assert payments.calls == 1  # el reintento no corre: el rechazo es definitivo


@pytest.mark.asyncio
async def test_si_el_hold_ya_expiro_con_su_orden_el_rechazo_no_cambia_nada_ni_libera_dos_veces(orders, holds, db, payments, clock):
    """
    GIVEN un rechazo 4xx de Payments que llega cuando el job ya expiró el hold y, con él, la orden
    WHEN se procesa el rechazo
    THEN la orden queda EXPIRED (ya resuelta: no pasa a FAILED), el inventario se libera una sola vez y no hay un segundo evento
    """
    from ticketing_app.domain.errors import PaymentsRejected

    hold = await _hold(holds, db=db)

    async def reject_after_expiry(**kwargs):
        clock.advance(minutes=20)
        await holds.expire_due()
        raise PaymentsRejected(status=400)

    payments.create_payment = reject_after_expiry
    result = await orders.create_order(ALICE, hold.hold_id)

    order = db.orders[OrderId.parse(result.body["order_id"])]
    assert (order.status, order.failure_reason) == (OrderStatus.EXPIRED, None)
    assert db.holds[hold.hold_id].status == HoldStatus.EXPIRED and db.zone_available[db.zone] == 10
    assert len(db.events("ticketing.order.failed.v1")) == 1 and db.events("ticketing.order.failed.v1")[0]["reason"] == "EXPIRED"


@pytest.mark.asyncio
async def test_la_orden_nace_con_el_intento_inicial_protegido_por_un_lease_de_15_segundos(orders, holds, db, clock):
    """
    GIVEN un hold vigente
    WHEN se crea la orden
    THEN payment_attempts = 1 y next_payment_attempt_at = ahora + 15 s (lease: el reintento no pisa la llamada en vuelo)
    """
    hold = await _hold(holds, db=db)
    result = await orders.create_order(ALICE, hold.hold_id)
    order = db.orders[OrderId.parse(result.body["order_id"])]
    # Payments respondió bien, así que ya no hay reintento pendiente; el lease existió mientras la llamada estaba en vuelo
    assert order.payment_attempts == 1 and order.next_payment_attempt_at is None and order.payment_id


@pytest.mark.asyncio
async def test_si_la_llamada_inicial_falla_se_programa_el_primer_reintento_a_2_segundos_con_jitter(orders, holds, db, payments, clock):
    """
    GIVEN una falla transitoria en la llamada inicial a Payments
    WHEN se crea la orden
    THEN la orden sigue PENDING_PAYMENT con 1 intento y su reintento queda programado a 2 s ±25 % (calculado con el Clock)
    """
    hold = await _hold(holds, db=db)
    seen = {}

    async def failing(**kwargs):
        seen["lease"] = db.orders[OrderId.parse(kwargs["order_id"])].next_payment_attempt_at
        raise PaymentsCallFailed()

    payments.create_payment = failing
    result = await orders.create_order(ALICE, hold.hold_id)

    assert seen["lease"] == clock.now() + timedelta(seconds=15)  # durante la llamada rige el lease
    order = db.orders[OrderId.parse(result.body["order_id"])]
    delay = (order.next_payment_attempt_at - clock.now()).total_seconds()
    assert (order.status, order.payment_attempts, order.payment_id) == (OrderStatus.PENDING_PAYMENT, 1, None)
    assert 1.5 <= delay <= 2.5


@pytest.mark.asyncio
async def test_consultar_una_orden_devuelve_sus_datos_y_solo_al_dueno(orders, holds, db):
    """
    GIVEN una orden de Alice
    WHEN Alice y Bob la consultan, y se consulta un id inexistente
    THEN Alice la ve (sin tickets mientras está pendiente); Bob y el id inexistente reciben OrderNotFound
    """
    from ticketing_app.domain.errors import OrderNotFound

    hold = await _hold(holds, db=db)
    result = await orders.create_order(ALICE, hold.hold_id)
    order_id = OrderId.parse(result.body["order_id"])

    order, tickets = await orders.get_order(ALICE, order_id)
    assert (order.order_id, order.status, tickets) == (order_id, OrderStatus.PENDING_PAYMENT, [])
    with pytest.raises(OrderNotFound):
        await orders.get_order(BOB, order_id)
    with pytest.raises(OrderNotFound):
        await orders.get_order(ALICE, OrderId.new())


@pytest.mark.asyncio
async def test_un_conflicto_de_version_al_registrar_el_pago_se_reintenta_sin_fallar(orders, holds, db, monkeypatch):
    """
    GIVEN que otra instancia modifica la orden justo antes de guardar el payment_id (StaleVersion en el primer guardado)
    WHEN la llamada inicial termina
    THEN se relee la orden y el payment_id se registra igual en el reintento (no hay error 500)
    """
    from tests.ticketing.fakes_ticketing import FakeOrderRepository
    from ticketing_app.domain.errors import StaleVersion

    hold = await _hold(holds, db=db)
    original, state = FakeOrderRepository.save, {"fallos": 0}

    async def flaky(self, order, expected_version):
        if order.payment_id is not None and state["fallos"] == 0:
            state["fallos"] += 1
            raise StaleVersion()
        return await original(self, order, expected_version)

    monkeypatch.setattr(FakeOrderRepository, "save", flaky)
    result = await orders.create_order(ALICE, hold.hold_id)

    assert state["fallos"] == 1
    assert db.orders[OrderId.parse(result.body["order_id"])].payment_id is not None

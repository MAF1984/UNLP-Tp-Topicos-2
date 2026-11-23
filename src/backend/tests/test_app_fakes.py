"""Tarea 4.2: cada fake en memoria cumple el contrato de su puerto (los mismos contratos valdrán para PostgreSQL)."""

import uuid
from datetime import timedelta

import pytest

from app.application.ports import (
    Clock,
    IdempotencyOutcome,
    IdempotencyRequest,
    IdentityPort,
    InboxGuard,
    Outbox,
    PaymentsClient,
    SeatInventory,
    UnitOfWork,
    ZoneInventory,
)
from app.domain.errors import (
    PaymentsCallFailed,
    PaymentsUnavailable,
    SeatNotFound,
    SeatUnavailable,
    StaleVersion,
    ZoneNotFound,
    ZoneSoldOut,
)
from app.domain.hold import Hold, HoldStatus
from app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from app.domain.money import Money
from app.domain.order import Order
from app.domain.refund import Refund
from app.infrastructure.adapters.identity_fake import FakeIdentityAdapter
from tests.fakes import FakeClock
from tests.fakes_ticketing import (
    FakeInboxGuard,
    FakeOutbox,
    FakePaymentsClient,
    FakeSeatInventory,
    FakeUnitOfWork,
    FakeZoneInventory,
    InMemoryDb,
)
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

EVENT = uuid.uuid4()


@pytest.fixture
def db():
    return InMemoryDb()


def _hold(clock, seats=(), zones=()):
    prices = {**{str(s): 1500 for s in seats}, **{str(z): 800 for z, _ in zones}}
    return Hold.create(
        HoldId.new(), UserId.new(), EVENT, tuple(seats), tuple(zones), now=clock.now(), unit_prices=prices, currency="ARS"
    )


def _req(key="k1", user="u1", body_hash="h1"):
    return IdempotencyRequest(user_id=user, method="POST", route="/orders", key=key, request_hash=body_hash)


# ------------------------------------------------------------------ Clock e Identity
def test_fake_clock_cumple_el_puerto_y_controla_el_tiempo():
    """GIVEN FakeClock WHEN avanza THEN es un Clock en UTC que solo se mueve cuando se lo pide"""
    clock = FakeClock()
    assert isinstance(clock, Clock)
    before = clock.now()
    assert clock.now() == before and before.utcoffset() == timedelta(0)
    assert clock.advance(minutes=1) == before + timedelta(minutes=1)


def test_fake_identity_cumple_el_puerto_y_es_configurable():
    """GIVEN FakeIdentityAdapter WHEN se cambia la identidad THEN current() devuelve la configurada"""
    fake = FakeIdentityAdapter()
    assert isinstance(fake, IdentityPort)
    other = str(uuid.uuid4())
    fake.set(other)
    assert fake.current(request=None).user_id == other  # type: ignore[arg-type]


# ------------------------------------------------------------------ repositorios
@pytest.mark.asyncio
async def test_hold_repository_guarda_copias_y_aplica_lock_optimista(db, clock):
    """
    GIVEN un hold guardado
    WHEN se lee y muta sin guardar, y luego se guarda con versión correcta e incorrecta
    THEN lo no guardado no persiste; una versión vieja lanza StaleVersion; list_due solo trae HELD vencidos
    """
    repo = FakeUnitOfWork(db).holds
    hold = _hold(clock, seats=[SeatId.new()])
    await repo.add(hold)

    loaded = await repo.get(hold.hold_id)
    loaded.extend(clock.now())
    assert (await repo.get(hold.hold_id)).version == 1  # la copia no se compartió

    await repo.save(loaded, expected_version=1)
    assert (await repo.get(hold.hold_id)).version == 2
    with pytest.raises(StaleVersion):
        await repo.save(loaded, expected_version=1)
    assert await repo.get(HoldId.new()) is None

    assert await repo.list_due(clock.now(), 10) == []
    clock.advance(minutes=14)  # 10 + 3 de extensión + 1
    assert [h.hold_id for h in await repo.list_due(clock.now(), 10)] == [hold.hold_id]


@pytest.mark.asyncio
async def test_order_repository_busca_por_id_y_por_hold_con_lock_optimista(db):
    """
    GIVEN una orden guardada
    WHEN se busca por order_id y por hold_id y se guarda con una versión vieja
    THEN se encuentra por ambos y la versión vieja lanza StaleVersion
    """
    repo = FakeUnitOfWork(db).orders
    order = Order.create(OrderId.new(), HoldId.new(), UserId.new(), Money(1000, "ARS"))
    await repo.add(order)
    assert (await repo.get(order.order_id)).order_id == order.order_id
    assert (await repo.get_by_hold(order.hold_id)).order_id == order.order_id
    assert await repo.get(OrderId.new()) is None
    order.register_payment("pay-1")
    await repo.save(order, expected_version=1)
    with pytest.raises(StaleVersion):
        await repo.save(order, expected_version=1)


@pytest.mark.asyncio
async def test_refund_repository_ignora_el_segundo_insert(db):
    """
    GIVEN un refund con refund_id determinístico
    WHEN se inserta dos veces
    THEN la primera devuelve True y la segunda False (ON CONFLICT DO NOTHING)
    """
    repo = FakeUnitOfWork(db).refunds
    refund = Refund.request(OrderId.new(), "pay-1", "FAILED_LATE_PAYMENT")
    assert await repo.add(refund) is True
    assert await repo.add(refund) is False
    assert (await repo.get(refund.refund_id)).payment_id == "pay-1"


# ------------------------------------------------------------------ idempotencia (D6)
@pytest.mark.asyncio
async def test_idempotency_store_cubre_las_ramas_de_d6(db, clock):
    """
    GIVEN el almacén de idempotencia
    WHEN se recorren las ramas de D6
    THEN: STARTED -> IN_PROGRESS (Retry-After >= 1) -> REPLAY tras complete; otro hash -> REUSED;
          release libera la clave; otro usuario es independiente
    """
    store = FakeUnitOfWork(db).idempotency
    assert (await store.begin(_req(), clock.now())).outcome == IdempotencyOutcome.STARTED

    in_progress = await store.begin(_req(), clock.now())
    assert in_progress.outcome == IdempotencyOutcome.IN_PROGRESS and in_progress.retry_after >= 1

    await store.complete(_req(), 202, {"order_id": "o1"}, clock.now())
    replay = await store.begin(_req(), clock.now())
    assert (replay.outcome, replay.response_status, replay.response_body) == (
        IdempotencyOutcome.REPLAY, 202, {"order_id": "o1"},
    )
    assert (await store.begin(_req(body_hash="otro"), clock.now())).outcome == IdempotencyOutcome.REUSED
    assert (await store.begin(_req(user="u2"), clock.now())).outcome == IdempotencyOutcome.STARTED

    await store.release(_req())
    assert (await store.begin(_req(), clock.now())).outcome == IdempotencyOutcome.STARTED


@pytest.mark.asyncio
async def test_idempotency_store_retoma_locks_vencidos_y_vence_a_las_24_horas(db, clock):
    """
    GIVEN una clave IN_PROGRESS cuyo lock venció, y una clave COMPLETED de hace más de 24 h
    WHEN se vuelve a llamar begin
    THEN ambas se tratan como nuevas (STARTED), según el Clock
    """
    store = FakeUnitOfWork(db).idempotency
    await store.begin(_req(key="a"), clock.now())
    await store.begin(_req(key="b"), clock.now())
    await store.complete(_req(key="b"), 202, {}, clock.now())

    clock.advance(seconds=31)
    assert (await store.begin(_req(key="a"), clock.now())).outcome == IdempotencyOutcome.STARTED  # retoma
    assert (await store.begin(_req(key="b"), clock.now())).outcome == IdempotencyOutcome.REPLAY

    clock.advance(hours=24)
    assert (await store.begin(_req(key="b"), clock.now())).outcome == IdempotencyOutcome.STARTED


# ------------------------------------------------------------------ Outbox / Inbox
@pytest.mark.asyncio
async def test_outbox_registra_eventos_e_inbox_deduplica(db):
    """
    GIVEN Outbox e InboxGuard fakes
    WHEN se agrega un evento y se consulta dos veces el mismo message_id
    THEN el evento queda registrado y first_time es True solo la primera vez (por consumidor)
    """
    uow = FakeUnitOfWork(db)
    assert isinstance(uow.outbox, Outbox) and isinstance(uow.inbox, InboxGuard)
    assert isinstance(uow.outbox, FakeOutbox) and isinstance(uow.inbox, FakeInboxGuard)
    await uow.outbox.add("ticketing.order.paid.v1", "o1", {"order_id": "o1"})
    assert db.outbox == [("ticketing.order.paid.v1", "o1", {"order_id": "o1"})]
    assert await uow.inbox.first_time("m1", "ticketing") is True
    assert await uow.inbox.first_time("m1", "ticketing") is False
    assert await uow.inbox.first_time("m1", "otro-consumidor") is True


# ------------------------------------------------------------------ Payments
@pytest.mark.asyncio
async def test_fake_payments_client_cuenta_llamadas_y_se_guiona():
    """
    GIVEN FakePaymentsClient
    WHEN se llama, se guiona un fallo y se abre el circuito
    THEN cuenta cada llamada, lanza el fallo guionado y ensure_available lanza PaymentsUnavailable
    """
    fake = FakePaymentsClient()
    assert isinstance(fake, PaymentsClient)
    ok = await fake.create_payment(order_id="o1", amount_minor=100, currency="ARS")
    assert ok["status"] == "SUCCEEDED" and fake.calls == 1
    assert fake.last_call == {"order_id": "o1", "amount_minor": 100, "currency": "ARS"}

    fake.script.append(PaymentsCallFailed())
    with pytest.raises(PaymentsCallFailed):
        await fake.create_payment(order_id="o1", amount_minor=100, currency="ARS")
    assert fake.calls == 2

    await fake.ensure_available()
    fake.circuit_open = True
    with pytest.raises(PaymentsUnavailable) as excinfo:
        await fake.ensure_available()
    assert excinfo.value.retry_after >= 1


# ------------------------------------------------------------------ UnitOfWork
@pytest.mark.asyncio
async def test_unit_of_work_confirma_o_revierte(db, clock):
    """
    GIVEN un UnitOfWork en memoria
    WHEN el bloque termina bien o con una excepción
    THEN confirma en el primer caso y revierte todo lo agregado en el segundo
    """
    ok = _hold(clock, seats=[SeatId.new()])
    async with FakeUnitOfWork(db) as uow:
        assert isinstance(uow, UnitOfWork)
        await uow.holds.add(ok)
    assert await FakeUnitOfWork(db).holds.get(ok.hold_id) is not None

    lost = _hold(clock, seats=[SeatId.new()])
    with pytest.raises(RuntimeError):
        async with FakeUnitOfWork(db) as uow:
            await uow.holds.add(lost)
            raise RuntimeError("falla")
    assert await FakeUnitOfWork(db).holds.get(lost.hold_id) is None


# ------------------------------------------------------------------ inventario
@pytest.mark.asyncio
async def test_seat_inventory_es_todo_o_nada_y_cede_holds_vencidos(db, clock):
    """
    GIVEN asientos A y B, con B retenido por otro hold
    WHEN se reserva [A, B], se libera el otro hold y se vence otro
    THEN falla sin retener A; un asiento inexistente da SeatNotFound; los vencidos se ceden; release libera
    """
    seats = FakeSeatInventory(db)
    assert isinstance(seats, SeatInventory)
    a, b = SeatId.new(), SeatId.new()
    db.add_seat(EVENT, a, 1500)
    db.add_seat(EVENT, b, 1500)

    first = _hold(clock, seats=[b])
    await seats.reserve(first, clock.now())
    with pytest.raises(SeatUnavailable):
        await seats.reserve(_hold(clock, seats=[a, b]), clock.now())
    assert (EVENT, a) not in db.seat_active  # A no quedó retenido

    with pytest.raises(SeatNotFound):
        await seats.reserve(_hold(clock, seats=[SeatId.new()]), clock.now())

    clock.advance(minutes=11)  # el hold de B venció
    taken = _hold(clock, seats=[b])
    await seats.reserve(taken, clock.now())
    assert db.seat_active[(EVENT, b)].hold_id == taken.hold_id

    await seats.release(taken, HoldStatus.RELEASED)
    assert (EVENT, b) not in db.seat_active

    quote = await seats.quote(EVENT, [a, b], ())
    assert (quote.currency, quote.unit_prices) == ("ARS", {str(a): 1500, str(b): 1500})
    with pytest.raises(SeatNotFound):
        await seats.quote(EVENT, [SeatId.new()], ())
    assert (await seats.quote(EVENT, (), [(ZoneId.new(), 1)])).unit_prices == {}  # no atiende zonas


@pytest.mark.asyncio
async def test_zone_inventory_decrementa_y_restituye_el_cupo(db, clock):
    """
    GIVEN una zona de capacidad 3
    WHEN se reservan 2, se pide 2 más, y se libera el primer hold
    THEN el segundo pedido da ZoneSoldOut sin cambios y release restituye exactamente 2
    """
    zones = FakeZoneInventory(db)
    assert isinstance(zones, ZoneInventory)
    z = ZoneId.new()
    db.add_zone(z, capacity=3, price_minor=800)

    first = _hold(clock, zones=[(z, 2)])
    await zones.reserve(first, clock.now())
    assert db.zone_available[z] == 1
    with pytest.raises(ZoneSoldOut):
        await zones.reserve(_hold(clock, zones=[(z, 2)]), clock.now())
    assert db.zone_available[z] == 1

    await zones.release(first, HoldStatus.EXPIRED)
    assert db.zone_available[z] == 3
    quote = await zones.quote(EVENT, (), [(z, 2)])
    assert (quote.currency, quote.unit_prices) == ("ARS", {str(z): 800})
    assert (await zones.quote(EVENT, [SeatId.new()], ())).unit_prices == {}  # no atiende asientos
    with pytest.raises(ZoneNotFound):
        await zones.quote(EVENT, (), [(ZoneId.new(), 1)])

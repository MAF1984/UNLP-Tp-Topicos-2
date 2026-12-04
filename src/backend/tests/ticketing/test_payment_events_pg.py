"""Tareas 10.7 y 10.11 contra PostgreSQL: pago tardío con una compra concurrente de otro cliente y resolución de
StaleVersion entre la confirmación del pago y la expiración simultáneas."""

import asyncio
import uuid

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient
from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import USER_A, USER_B, make_event, scalar, seed_event
from ticketing_app.application.event_consumer import process_event_retrying
from ticketing_app.application.expiration_service import ExpirationService
from ticketing_app.application.hold_service import HoldService
from ticketing_app.application.order_service import OrderService
from ticketing_app.application.payment_events_handler import PaymentEventsHandler
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId

ALICE, BOB = Identity(USER_A), Identity(USER_B)


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


async def pending_order(pg_uow, engine, clock, seats=("A1", "A2"), zones=None):
    """`zones` = {nombre: entradas del hold}; cada zona se siembra con 5 entradas de capacidad extra."""
    event = await seed_event(engine, make_event(seats=seats, zones={z: q + 5 for z, q in (zones or {}).items()}))
    hold = await HoldService(pg_uow, clock).create_hold(
        ALICE, event_id=uuid.UUID(event.event_id),
        seat_ids=[SeatId.parse(event.seats[s]) for s in seats],
        zones=[(ZoneId.parse(event.zones[z]), q) for z, q in (zones or {}).items()],
    )
    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    result = await OrderService(pg_uow, payments, clock).create_order(ALICE, hold.hold_id)
    return event, hold, OrderId.parse(result.body["order_id"])


def succeeded(order_id, payment_id="pay-1"):
    return {"message_id": str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1, "occurred_at": "x",
            "trace_id": "t", "aggregate_id": payment_id,
            "payload": {"payment_id": payment_id, "order_id": str(order_id), "amount_minor": 3000, "currency": "ARS"}}


async def process(pg_uow, clock, envelope):
    return await process_event_retrying(pg_uow, envelope, "ticketing", PaymentEventsHandler(pg_uow, clock).handle)


@pytest.mark.asyncio
async def test_pago_tardio_con_inventario_libre_vende_los_asientos_y_el_cupo_de_zona(engine, pg_uow, clock):
    """
    GIVEN una orden EXPIRED cuyo inventario (2 asientos y 3 entradas de zona) sigue libre
    WHEN llega el pago exitoso
    THEN se readquiere todo como SOLD, la orden pasa a PAID con sus tickets y las invariantes de inventario se cumplen
    """
    event, hold, order_id = await pending_order(pg_uow, engine, clock, zones={"GA": 3})
    clock.advance(minutes=14)
    await ExpirationService(pg_uow, clock).run_once()
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "EXPIRED"
    assert await scalar(engine, "SELECT available FROM zone_inventory") == 8

    await process(pg_uow, clock, succeeded(order_id))

    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold.hold_id.value) == "SOLD"
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE status = 'SOLD'") == 2
    assert await scalar(engine, "SELECT status FROM zone_hold WHERE hold_id = :h", h=hold.hold_id.value) == "SOLD"
    assert await scalar(engine, "SELECT available FROM zone_inventory") == 5  # capacidad 8 - 3 readquiridas
    assert await scalar(engine, "SELECT count(*) FROM ticket") == 5  # 2 asientos + 3 entradas de zona
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_pago_tardio_contra_una_compra_concurrente_de_otro_cliente_deja_un_unico_vendedor_del_asiento(engine, pg_uow, clock):
    """
    GIVEN una orden EXPIRED y otro cliente que pide el mismo asiento a la vez que llega el pago tardío
    WHEN corren en paralelo (varias rondas con asientos distintos)
    THEN en cada ronda el asiento termina con UNA sola asignación activa: o es del pago tardío (orden PAID) o del otro
         cliente (orden FAILED_LATE_PAYMENT con reembolso); nunca los dos
    """
    outcomes = set()
    for _ in range(8):
        event, hold, order_id = await pending_order(pg_uow, engine, clock, seats=("A1",))
        clock.advance(minutes=14)
        await ExpirationService(pg_uow, clock).run_once()
        seat = SeatId.parse(event.seats["A1"])

        async def other_buys(event_id=uuid.UUID(event.event_id), seat=seat):
            try:
                await HoldService(pg_uow, clock).create_hold(BOB, event_id=event_id, seat_ids=[seat], zones=())
                return "otro"
            except Exception:  # noqa: BLE001 - SeatUnavailable si ganó el pago tardío
                return "perdio"

        _, bob = await asyncio.gather(process(pg_uow, clock, succeeded(order_id)), other_buys())
        status = await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value)
        active = await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE seat_id = :s AND status IN ('HELD','SOLD')", s=seat.value)
        assert active == 1
        assert (status, bob) in {("PAID", "perdio"), ("FAILED_LATE_PAYMENT", "otro")}, (status, bob)
        outcomes.add(status)
        await assert_inventory_invariants(engine)
    assert outcomes  # al menos un desenlace; ambos son válidos según quién llegue primero


@pytest.mark.asyncio
async def test_stale_version_la_expiracion_gana_y_la_confirmacion_relee_y_termina_como_pago_tardio(engine, pg_uow, clock, monkeypatch):
    """
    GIVEN una orden pendiente cuyo hold ya venció por tiempo pero el job todavía no lo expiró
    WHEN la confirmación del pago lee el estado, la expiración lo expira y recién entonces la confirmación intenta guardar
    THEN la confirmación recibe StaleVersion, relee y reintenta: ve la orden EXPIRED y la resuelve como pago tardío
         (readquiere el inventario libre y queda PAID); nada se vende dos veces
    """
    from ticketing_app.infrastructure.adapters.postgres.hold_repository import PostgresHoldRepository

    event, hold, order_id = await pending_order(pg_uow, engine, clock)
    clock.advance(minutes=14)

    original_save, state = PostgresHoldRepository.save, {"first": True}

    async def save_after_expiration(self, hold_, expected_version):
        if state["first"]:
            state["first"] = False
            await ExpirationService(pg_uow, clock).run_once()  # la expiración gana la carrera y confirma primero
        return await original_save(self, hold_, expected_version)

    monkeypatch.setattr(PostgresHoldRepository, "save", save_after_expiration)

    await process(pg_uow, clock, succeeded(order_id))

    assert state["first"] is False
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE status = 'SOLD'") == 2
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE status IN ('HELD', 'SOLD')") == 2
    assert await scalar(engine, "SELECT count(*) FROM ticket") == 2
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.paid.v1'") == 1
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_stale_version_la_confirmacion_gana_y_la_expiracion_no_toca_la_orden_pagada(engine, pg_uow, clock):
    """
    GIVEN la confirmación del pago que termina antes que la expiración
    WHEN después corre el job
    THEN el hold está SOLD y la orden PAID: la expiración no los toca y el inventario sigue vendido una sola vez
    """
    event, hold, order_id = await pending_order(pg_uow, engine, clock)
    clock.advance(minutes=14)  # vencido por tiempo, pero aún HELD: la confirmación puede vender un hold vencido que nadie tomó

    await process(pg_uow, clock, succeeded(order_id))
    await ExpirationService(pg_uow, clock).run_once()

    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold.hold_id.value) == "SOLD"
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE status = 'SOLD'") == 2
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.failed.v1'") == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_dos_confirmaciones_del_mismo_pago_en_paralelo_dejan_una_sola_venta(engine, pg_uow, clock):
    """
    GIVEN dos mensajes del mismo pago (distinto message_id) que llegan a la vez
    WHEN se procesan en paralelo
    THEN hay una sola orden PAID, un solo juego de tickets y un solo evento order.paid (el segundo ve la orden final y la ignora)
    """
    event, hold, order_id = await pending_order(pg_uow, engine, clock)
    await asyncio.gather(process(pg_uow, clock, succeeded(order_id)), process(pg_uow, clock, succeeded(order_id)))
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
    assert await scalar(engine, "SELECT count(*) FROM ticket") == 2
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.paid.v1'") == 1
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.requested.v1'") == 0


@pytest.mark.adr_criteria
@pytest.mark.asyncio
async def test_el_mismo_mensaje_entregado_3_veces_contra_postgresql_produce_un_solo_efecto(engine, pg_uow, clock):
    """
    GIVEN un payment.succeeded que el broker entrega 3 veces (a la vez y con el mismo message_id)
    WHEN se procesa contra PostgreSQL
    THEN exactamente una entrega aplica el efecto: orden PAID, 2 tickets, un evento order.paid, un solo registro en el inbox
         y las invariantes de inventario se cumplen
    """
    event, hold, order_id = await pending_order(pg_uow, engine, clock)
    message = succeeded(order_id)
    results = await asyncio.gather(*[process(pg_uow, clock, message) for _ in range(3)])
    assert sorted(results) == [False, False, True]
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
    assert await scalar(engine, "SELECT count(*) FROM ticket") == 2
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.paid.v1'") == 1
    assert await scalar(engine, "SELECT count(*) FROM inbox WHERE message_id = :m", m=message["message_id"]) == 1
    await assert_inventory_invariants(engine)

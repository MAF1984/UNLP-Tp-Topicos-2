"""Tarea 10.11 (ampliada): la confirmación del pago y la expiración corren EN PARALELO de verdad contra PostgreSQL."""

import asyncio
import uuid

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient
from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import USER_A, make_event, scalar, seed_event
from ticketing_app.application.event_consumer import process_event_retrying
from ticketing_app.application.expiration_service import ExpirationService
from ticketing_app.application.hold_service import HoldService
from ticketing_app.application.order_service import OrderService
from ticketing_app.application.payment_events_handler import PaymentEventsHandler
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId

ROUNDS = 12


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


async def pending_order(pg_uow, engine, clock):
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    hold = await HoldService(pg_uow, clock).create_hold(
        Identity(USER_A), event_id=uuid.UUID(event.event_id), seat_ids=[SeatId.parse(s) for s in event.seats.values()], zones=()
    )
    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    result = await OrderService(pg_uow, payments, clock).create_order(Identity(USER_A), hold.hold_id)
    return hold, OrderId.parse(result.body["order_id"])


def succeeded(order_id):
    return {"message_id": str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1, "occurred_at": "x",
            "trace_id": "t", "aggregate_id": "pay-1",
            "payload": {"payment_id": "pay-1", "order_id": str(order_id), "amount_minor": 3000, "currency": "ARS"}}


@pytest.mark.asyncio
async def test_confirmacion_y_expiracion_en_paralelo_nunca_dejan_un_estado_inconsistente(engine, pg_uow, clock):
    """
    GIVEN órdenes cuyo hold venció por tiempo y todavía no fue expirado (la confirmación puede vender un hold vencido)
    WHEN la confirmación del pago y el job de expiración corren a la vez, sin ninguna intercalación forzada, varias rondas
    THEN ningún error escapa (los deadlocks o conflictos de versión se reintentan en el momento) y cada orden termina PAID,
         con sus 2 asientos SOLD una sola vez, 2 tickets y un solo evento order.paid; las invariantes de inventario se cumplen
    """
    handler = PaymentEventsHandler(pg_uow, clock)
    expiration = ExpirationService(pg_uow, clock)
    for _ in range(ROUNDS):
        hold, order_id = await pending_order(pg_uow, engine, clock)
        clock.advance(minutes=14)  # el hold venció por tiempo, pero sigue HELD

        confirmed, _ = await asyncio.gather(
            process_event_retrying(pg_uow, succeeded(order_id), "ticketing", handler.handle), expiration.run_once()
        )

        assert confirmed is True
        assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=order_id.value) == "PAID"
        assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold.hold_id.value) == "SOLD"
        assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE hold_id = :h AND status = 'SOLD'", h=hold.hold_id.value) == 2
        assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE hold_id = :h AND status IN ('HELD','EXPIRED')", h=hold.hold_id.value) == 0
        assert await scalar(engine, "SELECT count(*) FROM ticket WHERE order_id = :o", o=order_id.value) == 2
        assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.paid.v1' AND aggregate_id = :o", o=str(order_id)) == 1
        await assert_inventory_invariants(engine)
        async with engine.begin() as conn:  # cada ronda parte de cero
            from sqlalchemy import text
            await conn.execute(text("TRUNCATE ticket, refund, orders, seat_allocation, zone_hold, hold, outbox, inbox, "
                                    "idempotency_key, seat, zone_inventory, inventory_section CASCADE"))

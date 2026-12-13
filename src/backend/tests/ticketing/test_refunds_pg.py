"""Tests de integración contra PostgreSQL real para devoluciones, concurrencia e invariantes de inventario (ADR 008 rev. 2)."""

import asyncio
import uuid

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient
from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import (
    USER_A,
    USER_B,
    active_allocations,
    bearer,
    hold_payload,
    make_event,
    open_client,
    post_hold,
    post_order,
    scalar,
    seed_event,
    zone_available,
)
from ticketing_app.application.catalog_events_handler import CONSUMER as CATALOG_CONSUMER
from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
from ticketing_app.application.event_consumer import process_event, process_event_retrying
from ticketing_app.application.payment_events_handler import PaymentEventsHandler
from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

ADMIN_USER = "00000000-0000-0000-0000-0000000000ad"


async def _buy_paid_order(app, engine, clock, event, *, user=USER_A, seats=("A1",), zones=None, payment_id="pay-pg-1"):
    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    async with open_client(app, user=user) as client:
        h_resp = await post_hold(client, hold_payload(event, seats=seats, zones=zones))
        assert h_resp.status_code == 201, h_resp.text
        hold_id = h_resp.json()["hold_id"]
        o_resp = await post_order(client, hold_id)
        assert o_resp.status_code == 202, o_resp.text
        order_id = o_resp.json()["order_id"]

    env = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.payment.succeeded.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "trace-pg",
        "aggregate_id": payment_id,
        "payload": {"payment_id": payment_id, "order_id": order_id, "amount_minor": 230000, "currency": "ARS"},
    }
    await process_event_retrying(uow_factory, env, "ticketing", PaymentEventsHandler(uow_factory, clock).handle)
    return hold_id, order_id


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_saga_completa_contra_postgres_libera_asiento_y_zona_y_permite_recompra(make_app, engine, clock):
    """
    GIVEN una orden PAID con 1 asiento (A1) y 2 entradas de zona (GA, cap=5)
    WHEN el cliente solicita devolución, admin aprueba y llega payments.refund.completed.v1
    THEN orden y tickets pasan a REFUNDED, hold/seat_allocation/zone_hold a RELEASED,
         zone_inventory vuelve a 5, se cumplen las invariantes SQL, queda auditoría completa,
         y otro usuario (USER_B) puede volver a retener y comprar exactamente A1 y las 2 entradas de GA
    """
    payments = FakePaymentsClient()
    payments.script.extend([
        {"payment_id": "pay-1", "status": "UNKNOWN"},
        {"payment_id": "pay-2", "status": "UNKNOWN"},
    ])
    app = make_app(payments_client=payments)
    event = await seed_event(engine, make_event(seats=("A1",), zones={"GA": 5}))
    hold_id, order_id = await _buy_paid_order(
        app, engine, clock, event, user=USER_A, seats=("A1",), zones={"GA": 2}, payment_id="pay-1"
    )
    assert await active_allocations(engine, event.seats["A1"]) == 1
    assert await zone_available(engine, event.zones["GA"]) == 3

    async with open_client(app, user=USER_A) as client:
        req = await client.post(
            "/refunds",
            json={"order_id": order_id, "reason": "No puedo viajar"},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert req.status_code == 201, req.text
        refund_id = req.json()["refund_id"]

    async with open_client(app, user=None) as raw:
        apr = await raw.post(
            f"/refunds/{refund_id}/approve",
            json={"note": "Verificado"},
            headers=bearer(ADMIN_USER, role="admin"),
        )
        assert apr.status_code == 200, apr.text
        assert apr.json()["status"] == "REFUND_IN_PROGRESS"

    assert await scalar(engine, "SELECT count(*) FROM ticket WHERE order_id = :o AND status = 'REFUND_IN_PROGRESS'", o=uuid.UUID(order_id)) == 3
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.requested.v1'") == 1

    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    completed_env = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.refund.completed.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "trace-done",
        "aggregate_id": "pay-1",
        "payload": {"payment_id": "pay-1", "refund_id": refund_id},
    }
    await process_event_retrying(uow_factory, completed_env, "ticketing", PaymentEventsHandler(uow_factory, clock).handle)

    assert await scalar(engine, "SELECT status FROM refund WHERE refund_id = :r", r=uuid.UUID(refund_id)) == "COMPLETED"
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=uuid.UUID(order_id)) == "REFUNDED"
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=uuid.UUID(hold_id)) == "RELEASED"
    assert await scalar(engine, "SELECT count(*) FROM ticket WHERE order_id = :o AND status = 'REFUNDED'", o=uuid.UUID(order_id)) == 3
    assert await active_allocations(engine, event.seats["A1"]) == 0
    assert await zone_available(engine, event.zones["GA"]) == 5
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'ticketing.order.refunded.v1'") == 1
    assert await scalar(engine, "SELECT count(*) FROM refund_audit_log WHERE refund_id = :r", r=uuid.UUID(refund_id)) == 3
    await assert_inventory_invariants(engine)

    # USER_B puede volver a comprar el asiento y el cupo liberados
    _, bob_order_id = await _buy_paid_order(
        app, engine, clock, event, user=USER_B, seats=("A1",), zones={"GA": 2}, payment_id="pay-2"
    )
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=uuid.UUID(bob_order_id)) == "PAID"
    assert await active_allocations(engine, event.seats["A1"]) == 1
    assert await zone_available(engine, event.zones["GA"]) == 3
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_solicitudes_paralelas_de_refund_sobre_misma_orden_crean_un_unico_refund_activo(make_app, engine, clock):
    """
    GIVEN una orden PAID
    WHEN llegan 5 POST /refunds en paralelo con distintas Idempotency-Key
    THEN exactamente 1 responde 201 y los otros 4 responden 409 REFUND_ALREADY_ACTIVE (uq_refund_active_order)
    """
    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-race", "status": "UNKNOWN"})
    app = make_app(payments_client=payments)
    event = await seed_event(engine, make_event(seats=("A1",)))
    _, order_id = await _buy_paid_order(app, engine, clock, event, payment_id="pay-race")

    async with open_client(app, user=USER_A) as client:
        responses = await asyncio.gather(
            *[
                client.post(
                    "/refunds",
                    json={"order_id": order_id, "reason": f"Intento {i}"},
                    headers={"Idempotency-Key": str(uuid.uuid4())},
                )
                for i in range(5)
            ]
        )

    codes = sorted(r.status_code for r in responses)
    assert codes == [201, 409, 409, 409, 409]
    assert all(r.json()["code"] == "REFUND_ALREADY_ACTIVE" for r in responses if r.status_code == 409)
    assert await scalar(engine, "SELECT count(*) FROM refund WHERE order_id = :o", o=uuid.UUID(order_id)) == 1


@pytest.mark.asyncio
async def test_refund_failed_contra_postgres_restaura_tickets_conserva_inventario_y_permite_reintento(
    make_app, engine, clock
):
    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-fail", "status": "UNKNOWN"})
    app = make_app(payments_client=payments)
    event = await seed_event(engine, make_event(seats=("A1",), zones={"GA": 4}))
    _, order_id = await _buy_paid_order(app, engine, clock, event, seats=("A1",), zones={"GA": 1}, payment_id="pay-fail")

    async with open_client(app, user=USER_A) as client:
        first = await client.post(
            "/refunds",
            json={"order_id": order_id, "reason": "Intento 1"},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        first_id = first.json()["refund_id"]

    async with open_client(app, user=None) as raw:
        await raw.post(f"/refunds/{first_id}/approve", headers=bearer(ADMIN_USER, role="admin"))

    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    failed_env = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.refund.failed.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "trace-fail",
        "aggregate_id": "pay-fail",
        "payload": {"payment_id": "pay-fail", "refund_id": first_id, "reason": "BANK_DECLINED"},
    }
    await process_event_retrying(uow_factory, failed_env, "ticketing", PaymentEventsHandler(uow_factory, clock).handle)

    assert await scalar(engine, "SELECT status FROM refund WHERE refund_id = :r", r=uuid.UUID(first_id)) == "FAILED"
    assert await scalar(engine, "SELECT status FROM orders WHERE order_id = :o", o=uuid.UUID(order_id)) == "PAID"
    assert await scalar(engine, "SELECT count(*) FROM ticket WHERE order_id = :o AND status = 'ISSUED'", o=uuid.UUID(order_id)) == 2
    assert await active_allocations(engine, event.seats["A1"]) == 1
    assert await zone_available(engine, event.zones["GA"]) == 3
    await assert_inventory_invariants(engine)

    # Nuevo intento permitido con nuevo refund_id
    async with open_client(app, user=USER_A) as client:
        second = await client.post(
            "/refunds",
            json={"order_id": order_id, "reason": "Intento 2"},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert second.status_code == 201 and second.json()["refund_id"] != first_id


@pytest.mark.asyncio
async def test_cancelacion_de_evento_en_postgres_encola_refunds_por_lotes(make_app, engine, clock):
    payments = FakePaymentsClient()
    payments.script.extend([{"payment_id": f"pay-c-{i}", "status": "UNKNOWN"} for i in range(3)])
    app = make_app(payments_client=payments)
    event = await seed_event(engine, make_event(seats=("A1", "A2", "A3")))
    for idx, seat in enumerate(("A1", "A2", "A3")):
        await _buy_paid_order(app, engine, clock, event, seats=(seat,), payment_id=f"pay-c-{idx}")

    cancel_env = {
        "message_id": str(uuid.uuid4()),
        "type": "catalog.event.cancelled.v1",
        "version": 1,
        "occurred_at": "2026-12-01T12:00:00+00:00",
        "trace_id": "trace-cancel",
        "aggregate_id": event.event_id,
        "payload": {
            "event_id": event.event_id,
            "title": "Evento de prueba",
            "category": "MUSIC",
            "owner_id": str(uuid.uuid4()),
            "participants": [],
            "starts_at": "2027-03-20T22:00:00+00:00",
            "status": "CANCELLED",
            "previous_status": "PUBLISHED",
            "cancelled_at": "2026-12-01T12:00:00+00:00",
        },
    }
    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    handler = CatalogEventsHandler(clock=clock, cancel_batch_size=2)
    await process_event(uow_factory, cancel_env, CATALOG_CONSUMER, handler.handle)

    assert await scalar(engine, "SELECT count(*) FROM refund WHERE kind = 'EVENT_CANCELLED' AND status = 'REFUND_IN_PROGRESS'") == 3
    assert await scalar(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.refund.requested.v1'") == 3
    assert await scalar(engine, "SELECT count(*) FROM ticket WHERE status = 'REFUND_IN_PROGRESS'") == 3

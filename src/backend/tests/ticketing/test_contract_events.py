"""Tarea 11.2: los eventos que Ticketing publica de verdad cumplen el envelope de D9."""

import uuid

import pytest

from tests.shared.envelope_contract import assert_valid_envelope


async def pending_envelopes(engine, uow_factory) -> list[dict]:
    async with uow_factory() as uow:
        return [m.to_envelope() for m in await uow.outbox.claim_pending(100)]


@pytest.mark.asyncio
async def test_los_eventos_de_ticketing_cumplen_el_envelope(make_app, engine, clock):
    """
    GIVEN un flujo real: hold, orden y pago exitoso procesado
    WHEN se leen los eventos pendientes del outbox
    THEN está la orden pagada y todos cumplen el envelope de D9 (campos, versión del tipo, fecha con zona)
    """
    from tests.ticketing.fakes_ticketing import FakePaymentsClient
    from tests.ticketing.support_ticketing import (
        hold_payload,
        make_event,
        open_client,
        post_hold,
        post_order,
        seed_event,
    )
    from ticketing_app.application.event_consumer import process_event_retrying
    from ticketing_app.application.payment_events_handler import PaymentEventsHandler
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app(payments_client=payments)) as client:
        hold = (await post_hold(client, hold_payload(event, seats=("A1",)))).json()
        order = (await post_order(client, hold["hold_id"])).json()

    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    succeeded = {"message_id": str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1,
                 "occurred_at": clock.now().isoformat(), "trace_id": "t", "aggregate_id": "pay-1",
                 "payload": {"payment_id": "pay-1", "order_id": order["order_id"], "amount_minor": 3000, "currency": "ARS"}}
    await process_event_retrying(uow_factory, succeeded, "ticketing", PaymentEventsHandler(uow_factory, clock).handle)

    envelopes = await pending_envelopes(engine, uow_factory)
    types = {e["type"] for e in envelopes}
    assert "ticketing.order.paid.v1" in types, types
    for envelope in envelopes:
        assert_valid_envelope(envelope, envelope["type"])
        assert envelope["type"].startswith("ticketing.")

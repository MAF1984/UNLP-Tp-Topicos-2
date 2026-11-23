"""Tarea 11.2: los eventos que Payments publica de verdad cumplen el envelope de D9."""

import pytest

from tests.envelope_contract import assert_valid_envelope
from tests.support_payments import only_payments

pytestmark = only_payments


@pytest.mark.asyncio
async def test_los_eventos_de_payments_cumplen_el_envelope(make_app, engine, clock):
    """
    GIVEN un pago creado en Payments (la pasarela simulada lo resuelve)
    WHEN se leen los eventos pendientes del outbox
    THEN hay al menos un evento payments.* y todos cumplen el envelope de D9
    """
    from app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork
    from tests.support_payments import open_client, payment_body, post_payment

    async with await open_client(make_app()) as client:
        resp = await post_payment(client, payment_body())
        assert resp.status_code in (200, 201, 202), resp.text

    async with PostgresUnitOfWork(engine, clock=clock) as uow:
        envelopes = [m.to_envelope() for m in await uow.outbox.claim_pending(100)]
    assert envelopes, "el pago debería haber publicado al menos un evento"
    for envelope in envelopes:
        assert_valid_envelope(envelope, envelope["type"])
        assert envelope["type"].startswith("payments.")

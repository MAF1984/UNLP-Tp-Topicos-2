"""Tareas 2.7 y 2.8: Idempotency-Key sobre POST /orders con FakePaymentsClient contador (D6, D7, D8)."""

import asyncio
import uuid
from collections import Counter

import pytest

from tests.support_ticketing import (
    assert_error,
    hold_payload,
    make_event,
    make_fake_payments_client,
    only_ticketing,
    open_client,
    post_hold,
    post_order,
    scalar,
    seed_event,
)

pytestmark = only_ticketing


async def _hold_id(client, engine, seat="A1") -> str:
    event = await seed_event(engine, make_event(seats=(seat,)))
    resp = await post_hold(client, hold_payload(event, seats=(seat,)))
    assert resp.status_code == 201, resp.text
    return resp.json()["hold_id"]


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_misma_clave_10_veces_en_paralelo_crea_una_orden_y_un_cobro(make_app, engine):
    """
    GIVEN un hold vigente y un Payments fake contador
    WHEN se envía 10 veces en paralelo POST /orders con la misma clave y payload
    THEN hay 1 orden, 1 llamada de cobro y cada respuesta es 202 o 409 IDEMPOTENCY_IN_PROGRESS
    """
    payments = make_fake_payments_client()
    async with open_client(make_app(payments_client=payments)) as client:
        hold_id = await _hold_id(client, engine)
        key = str(uuid.uuid4())

        responses = await asyncio.gather(*[post_order(client, hold_id, key) for _ in range(10)])

        assert set(Counter(r.status_code for r in responses)) <= {202, 409}, [r.text for r in responses]
        assert any(r.status_code == 202 for r in responses)
        for r in responses:
            if r.status_code == 409:
                assert_error(r, 409, "IDEMPOTENCY_IN_PROGRESS")
        assert len({r.json()["order_id"] for r in responses if r.status_code == 202}) == 1
        assert await scalar(engine, "SELECT count(*) FROM orders") == 1
        assert payments.calls == 1


@pytest.mark.asyncio
async def test_con_el_breaker_abierto_503_sin_orden_ni_extension_y_la_clave_sigue_disponible(make_app, engine):
    """
    GIVEN el Circuit Breaker de Payments abierto
    WHEN se envía POST /orders con la clave K
    THEN responde 503 PAYMENTS_UNAVAILABLE con Retry-After, sin orden ni extensión del hold;
         y al recuperarse Payments, reintentar K con el mismo payload da 202 con una sola orden
    """
    payments = make_fake_payments_client()
    payments.circuit_open = True
    async with open_client(make_app(payments_client=payments)) as client:
        hold_id = await _hold_id(client, engine)
        key = str(uuid.uuid4())

        resp = await post_order(client, hold_id, key)

        assert_error(resp, 503, "PAYMENTS_UNAVAILABLE")
        assert int(resp.headers["Retry-After"]) >= 1
        assert await scalar(engine, "SELECT count(*) FROM orders") == 0
        assert await scalar(engine, "SELECT extension_count FROM hold WHERE hold_id = :h", h=hold_id) == 0
        assert payments.calls == 0

        payments.circuit_open = False
        retry = await post_order(client, hold_id, key)

        assert retry.status_code == 202, retry.text
        assert await scalar(engine, "SELECT count(*) FROM orders") == 1
        assert payments.calls == 1

"""Tarea 2.10: escenarios restantes de ticketing-orders-idempotency (propiedad, vencimiento, extensión, consulta)."""

import uuid

import pytest

from tests.support_ticketing import (
    USER_B,
    assert_error,
    hold_payload,
    make_event,
    make_fake_payments_client,
    only_ticketing,
    open_client,
    post_hold,
    post_order,
    seed_event,
)

pytestmark = only_ticketing


async def _make_hold(client, engine) -> str:
    event = await seed_event(engine, make_event(seats=("A1",)))
    resp = await post_hold(client, hold_payload(event, seats=("A1",)))
    assert resp.status_code == 201, resp.text
    return resp.json()["hold_id"]


@pytest.mark.asyncio
async def test_orden_sobre_hold_ajeno_responde_404(make_app, engine):
    """
    GIVEN un hold del usuario A
    WHEN el usuario B envía POST /orders con ese hold_id
    THEN responde 404 HOLD_NOT_FOUND (no se revela que existe)
    """
    async with open_client(make_app(payments_client=make_fake_payments_client())) as client:
        hold_id = await _make_hold(client, engine)
        client.app.state.identity.set(USER_B)

        resp = await post_order(client, hold_id)

        assert_error(resp, 404, "HOLD_NOT_FOUND")


@pytest.mark.asyncio
async def test_orden_sobre_hold_inexistente_responde_404(client):
    """
    GIVEN un hold_id que no existe
    WHEN se envía POST /orders
    THEN responde 404 HOLD_NOT_FOUND
    """
    resp = await post_order(client, str(uuid.uuid4()))
    assert_error(resp, 404, "HOLD_NOT_FOUND")


@pytest.mark.asyncio
async def test_orden_sobre_hold_vencido_responde_409(make_app, engine, clock):
    """
    GIVEN un hold cuyo held_until ya pasó (FakeClock +11 min)
    WHEN se envía POST /orders
    THEN responde 409 HOLD_EXPIRED
    """
    async with open_client(make_app(payments_client=make_fake_payments_client())) as client:
        hold_id = await _make_hold(client, engine)
        clock.advance(minutes=11)

        resp = await post_order(client, hold_id)

        assert_error(resp, 409, "HOLD_EXPIRED")


@pytest.mark.asyncio
async def test_segunda_extension_responde_409(make_app, engine):
    """
    GIVEN un hold ya extendido una vez por una primera orden
    WHEN se envía otro POST /orders (clave distinta) sobre el mismo hold
    THEN responde 409 HOLD_ALREADY_EXTENDED
    """
    async with open_client(make_app(payments_client=make_fake_payments_client())) as client:
        hold_id = await _make_hold(client, engine)
        first = await post_order(client, hold_id)
        assert first.status_code == 202, first.text

        second = await post_order(client, hold_id)

        assert_error(second, 409, "HOLD_ALREADY_EXTENDED")


@pytest.mark.asyncio
async def test_consultar_orden_propia_responde_200(make_app, engine):
    """
    GIVEN una orden creada por el usuario A
    WHEN A envía GET /orders/{id}
    THEN responde 200 con la orden en PENDING_PAYMENT
    """
    async with open_client(make_app(payments_client=make_fake_payments_client())) as client:
        hold_id = await _make_hold(client, engine)
        created = await post_order(client, hold_id)
        assert created.status_code == 202, created.text
        order_id = created.json()["order_id"]

        resp = await client.get(f"/orders/{order_id}")

        assert resp.status_code == 200, resp.text
        assert resp.json()["order_id"] == order_id
        assert resp.json()["status"] == "PENDING_PAYMENT"


@pytest.mark.asyncio
async def test_consultar_orden_inexistente_responde_404(client):
    """
    GIVEN un order_id que no existe
    WHEN se envía GET /orders/{id}
    THEN responde 404 ORDER_NOT_FOUND
    """
    resp = await client.get(f"/orders/{uuid.uuid4()}")
    assert_error(resp, 404, "ORDER_NOT_FOUND")


@pytest.mark.asyncio
async def test_consultar_orden_ajena_responde_404(make_app, engine):
    """
    GIVEN una orden del usuario A
    WHEN el usuario B envía GET /orders/{id}
    THEN responde 404 ORDER_NOT_FOUND
    """
    async with open_client(make_app(payments_client=make_fake_payments_client())) as client:
        hold_id = await _make_hold(client, engine)
        created = await post_order(client, hold_id)
        assert created.status_code == 202, created.text
        client.app.state.identity.set(USER_B)

        resp = await client.get(f"/orders/{created.json()['order_id']}")

        assert_error(resp, 404, "ORDER_NOT_FOUND")

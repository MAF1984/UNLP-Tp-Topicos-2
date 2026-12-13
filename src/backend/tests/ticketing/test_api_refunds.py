"""Tests de API REST para /refunds: RBAC en defensa en profundidad, Idempotency-Key, paginación, métricas y logs."""

import logging
import uuid
from datetime import timedelta

import pytest

from tests.ticketing.fakes_ticketing import FakePaymentsClient
from tests.ticketing.support_ticketing import (
    USER_A,
    USER_B,
    assert_error,
    bearer,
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

ADMIN_USER = "00000000-0000-0000-0000-0000000000ad"
OWNER_USER = "00000000-0000-0000-0000-00000000000e"


async def _seed_paid(app, engine, clock, event, *, user=USER_A, seat="A1", payment_id="pay-api-1"):
    uow_factory = lambda: PostgresUnitOfWork(engine, clock=clock)  # noqa: E731
    async with open_client(app, user=user) as client:
        h = await post_hold(client, hold_payload(event, seats=(seat,)))
        assert h.status_code == 201, h.text
        o = await post_order(client, h.json()["hold_id"])
        assert o.status_code == 202, o.text
        order_id = o.json()["order_id"]

    env = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.payment.succeeded.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "t",
        "aggregate_id": payment_id,
        "payload": {"payment_id": payment_id, "order_id": order_id, "amount_minor": 150000, "currency": "ARS"},
    }
    await process_event_retrying(uow_factory, env, "ticketing", PaymentEventsHandler(uow_factory, clock).handle)
    return order_id


@pytest.mark.asyncio
async def test_post_refunds_idempotencia_rbac_y_errores_de_negocio(make_app, engine, clock):
    payments = FakePaymentsClient()
    payments.script.extend([
        {"payment_id": "pay-1", "status": "UNKNOWN"},
        {"payment_id": "pay-2", "status": "UNKNOWN"},
    ])
    app = make_app(payments_client=payments)
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    order_id = await _seed_paid(app, engine, clock, event, user=USER_A, seat="A1", payment_id="pay-1")

    # Sin JWT -> 401
    async with open_client(app, user=None) as anon:
        r = await anon.post("/refunds", json={"order_id": order_id}, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert_error(r, 401, "UNAUTHENTICATED")

        # Rol admin o event_owner -> 403
        for role_user, role in ((ADMIN_USER, "admin"), (OWNER_USER, "event_owner")):
            r = await anon.post(
                "/refunds",
                json={"order_id": order_id},
                headers={**bearer(role_user, role=role), "Idempotency-Key": str(uuid.uuid4())},
            )
            assert_error(r, 403, "FORBIDDEN")

    # Sin Idempotency-Key -> 422
    async with open_client(app, user=USER_A) as alice:
        r = await alice.post("/refunds", json={"order_id": order_id})
        assert_error(r, 422, "IDEMPOTENCY_KEY_REQUIRED")

        # Replay idempotente
        key = str(uuid.uuid4())
        first = await alice.post("/refunds", json={"order_id": order_id, "reason": "Cambio"}, headers={"Idempotency-Key": key})
        assert first.status_code == 201
        assert first.headers.get("Cache-Control") == "private, no-store"
        replay = await alice.post("/refunds", json={"order_id": order_id, "reason": "Cambio"}, headers={"Idempotency-Key": key})
        assert replay.status_code == 201 and replay.headers.get("Idempotent-Replay") == "true"
        assert replay.json() == first.json()

        # Orden no PAID -> 409 ORDER_NOT_PAID
        h2 = await post_hold(alice, hold_payload(event, seats=("A2",)))
        o2 = await post_order(alice, h2.json()["hold_id"])
        unpaid = await alice.post(
            "/refunds",
            json={"order_id": o2.json()["order_id"]},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert_error(unpaid, 409, "ORDER_NOT_PAID")

    # Otro cliente -> 404 ORDER_NOT_FOUND
    async with open_client(app, user=USER_B) as bob:
        foreign = await bob.post(
            "/refunds",
            json={"order_id": order_id},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert_error(foreign, 404, "ORDER_NOT_FOUND")


@pytest.mark.asyncio
async def test_ventana_48h_listado_paginado_aprobacion_rechazo_y_observabilidad(make_app, engine, clock, caplog):
    payments = FakePaymentsClient()
    payments.script.extend([
        {"payment_id": "pay-a", "status": "UNKNOWN"},
        {"payment_id": "pay-b", "status": "UNKNOWN"},
        {"payment_id": "pay-soon", "status": "UNKNOWN"},
    ])
    app = make_app(payments_client=payments)

    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    order_a = await _seed_paid(app, engine, clock, event, user=USER_A, seat="A1", payment_id="pay-a")
    order_b = await _seed_paid(app, engine, clock, event, user=USER_B, seat="A2", payment_id="pay-b")

    # Evento dentro de las 48 h -> REFUND_WINDOW_CLOSED
    soon_event = make_event(seats=("B1",))
    soon_event.message["payload"]["starts_at"] = (clock.now() + timedelta(hours=24)).isoformat()
    await seed_event(engine, soon_event)
    order_soon = await _seed_paid(app, engine, clock, soon_event, user=USER_A, seat="B1", payment_id="pay-soon")

    with caplog.at_level(logging.INFO, logger="ticketing.refunds"):
        async with open_client(app, user=USER_A) as alice:
            closed = await alice.post(
                "/refunds",
                json={"order_id": order_soon, "reason": "Muy cerca"},
                headers={"Idempotency-Key": str(uuid.uuid4())},
            )
            assert_error(closed, 409, "REFUND_WINDOW_CLOSED")

            ra = (
                await alice.post(
                    "/refunds",
                    json={"order_id": order_a, "reason": "Motivo A"},
                    headers={"Idempotency-Key": str(uuid.uuid4())},
                )
            ).json()

        async with open_client(app, user=USER_B) as bob:
            rb = (
                await bob.post(
                    "/refunds",
                    json={"order_id": order_b, "reason": "Motivo B"},
                    headers={"Idempotency-Key": str(uuid.uuid4())},
                )
            ).json()

            # Bob solo ve su refund y recibe 404 por el de Alice
            bob_list = await bob.get("/refunds")
            assert bob_list.status_code == 200 and bob_list.json()["total"] == 1
            assert bob_list.headers.get("Cache-Control") == "private, no-store"
            assert_error(await bob.get(f"/refunds/{ra['refund_id']}"), 404, "REFUND_NOT_FOUND")
            # Cliente no puede aprobar ni rechazar -> 403
            assert_error(await bob.post(f"/refunds/{rb['refund_id']}/approve"), 403, "FORBIDDEN")
            assert_error(await bob.post(f"/refunds/{rb['refund_id']}/reject", json={"reason": "No"}), 403, "FORBIDDEN")

        async with open_client(app, user=None) as raw:
            # event_owner no puede listar -> 403
            assert_error(await raw.get("/refunds", headers=bearer(OWNER_USER, role="event_owner")), 403, "FORBIDDEN")

            # Admin pagina todas las solicitudes
            adm = bearer(ADMIN_USER, role="admin")
            page1 = await raw.get("/refunds?status=REQUESTED&page=1&page_size=1", headers=adm)
            assert page1.status_code == 200
            assert page1.json()["total"] == 2 and len(page1.json()["items"]) == 1

            # Admin aprueba A y rechaza B
            apr = await raw.post(f"/refunds/{ra['refund_id']}/approve", json={"note": "OK"}, headers=adm)
            assert apr.status_code == 200 and apr.json()["status"] == "REFUND_IN_PROGRESS"
            assert_error(await raw.post(f"/refunds/{ra['refund_id']}/approve", headers=adm), 409, "REFUND_INVALID_STATE")

            rej = await raw.post(f"/refunds/{rb['refund_id']}/reject", json={"reason": "Fuera de política"}, headers=adm)
            assert rej.status_code == 200 and rej.json()["status"] == "REJECTED"
            assert_error(await raw.post(f"/refunds/{uuid.uuid4()}/approve", headers=adm), 404, "REFUND_NOT_FOUND")

            # Métricas Prometheus exponen ticketing_refunds_total
            metrics = await raw.get("/metrics")
            assert metrics.status_code == 200
            assert "ticketing_refunds_total" in metrics.text
            assert 'status="REQUESTED"' in metrics.text
            assert 'status="REFUND_IN_PROGRESS"' in metrics.text
            assert 'status="REJECTED"' in metrics.text

    assert any(ra["refund_id"] in rec.getMessage() for rec in caplog.records)

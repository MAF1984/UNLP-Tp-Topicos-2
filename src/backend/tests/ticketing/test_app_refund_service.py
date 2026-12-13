"""Tests de aplicación para RefundService, cierre de Saga en PaymentEventsHandler y cancelación masiva en CatalogEventsHandler (ADR 008 rev. 2)."""

import logging
import uuid
from datetime import timedelta

import pytest

from tests.shared.catalog_event_samples import EVENT_ID, envelope_for
from tests.ticketing.fakes_ticketing import FakePaymentsClient, FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A, USER_B
from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
from ticketing_app.application.event_consumer import process_event, process_event_retrying
from ticketing_app.application.hold_service import HoldService
from ticketing_app.application.order_service import OrderService
from ticketing_app.application.payment_events_handler import ORDER_REFUNDED_EVENT, PaymentEventsHandler
from ticketing_app.application.ports import EventSaleStatus, IdempotencyRequest
from ticketing_app.application.refund_service import RefundService
from ticketing_app.domain.errors import (
    Forbidden,
    InvalidRequest,
    OrderNotFound,
    OrderNotPaid,
    RefundAlreadyActive,
    RefundInvalidState,
    RefundNotFound,
    RefundWindowClosed,
    StaleVersion,
)
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId
from ticketing_app.domain.order import OrderStatus
from ticketing_app.domain.refund import RefundAuditAction, RefundKind, RefundStatus
from ticketing_app.domain.ticket import TicketStatus

EVENT = uuid.UUID(EVENT_ID)
ADMIN_ID = "33333333-3333-4333-8333-333333333333"
ALICE = Identity(USER_A, role="client")
BOB = Identity(USER_B, role="client")
ADMIN = Identity(ADMIN_ID, role="admin")


class RecordingInvalidator:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, str]] = []

    async def invalidate(self, event_id: uuid.UUID, reason: str) -> None:
        self.calls.append((event_id, reason))


@pytest.fixture
def db():
    d = InMemoryDb()
    d.seats = [SeatId.new() for _ in range(6)]
    for seat in d.seats:
        d.add_seat(EVENT, seat, 1500)
    d.zone = ZoneId.new()
    d.add_zone(d.zone, capacity=20, price_minor=800)
    return d


@pytest.fixture
def uow(db, clock):
    return lambda: FakeUnitOfWork(db, clock)


@pytest.fixture
def invalidator():
    return RecordingInvalidator()


@pytest.fixture
def refund_service(uow, clock):
    return RefundService(uow, clock)


@pytest.fixture
def payment_handler(uow, clock, invalidator):
    return PaymentEventsHandler(uow, clock, availability_invalidator=invalidator)


@pytest.fixture
def catalog_handler(clock, invalidator):
    return CatalogEventsHandler(invalidator, clock=clock, cancel_batch_size=2)


async def seed_paid_order(
    db,
    uow,
    clock,
    payment_handler,
    *,
    identity: Identity = ALICE,
    seat_slice: slice = slice(0, 2),
    zone_qty: int = 2,
    payment_id: str | None = None,
    starts_in_hours: float | None = 72.0,
):
    if starts_in_hours is not None:
        async with uow() as tx:
            await tx.catalog.upsert_event_sale(
                EVENT,
                EventSaleStatus.ON_SALE,
                clock.now() - timedelta(hours=1),
                starts_at=clock.now() + timedelta(hours=starts_in_hours),
            )
    hold = await HoldService(uow, clock).create_hold(
        identity,
        event_id=EVENT,
        seat_ids=db.seats[seat_slice],
        zones=[(db.zone, zone_qty)] if zone_qty else (),
    )
    pay_id = payment_id or f"pay-{uuid.uuid4().hex[:8]}"
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": pay_id, "status": "SUCCEEDED"})
    created = await OrderService(uow, payments, clock).create_order(identity, hold.hold_id)
    order_id = OrderId.parse(created.body["order_id"])
    envelope = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.payment.succeeded.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "trace-pay",
        "aggregate_id": pay_id,
        "payload": {
            "payment_id": pay_id,
            "order_id": str(order_id),
            "amount_minor": 4600,
            "currency": "ARS",
        },
    }
    await process_event_retrying(uow, envelope, "ticketing", payment_handler.handle)
    return db.orders[order_id], db.holds[hold.hold_id]


def refund_result_envelope(kind: str, refund_id: str, payment_id: str, **extra):
    return {
        "message_id": str(uuid.uuid4()),
        "type": f"payments.refund.{kind}.v1",
        "version": 1,
        "occurred_at": "2026-12-01T12:00:00+00:00",
        "trace_id": "trace-ref",
        "aggregate_id": payment_id,
        "payload": {"payment_id": payment_id, "refund_id": refund_id, **extra},
    }


# ------------------------------------------------------------------ solicitud del cliente
@pytest.mark.asyncio
async def test_solicitud_valida_crea_refund_requested_conserva_tickets_y_registra_auditoria(
    db, uow, clock, refund_service, payment_handler
):
    """
    GIVEN una orden PAID con 2 asientos y 2 entradas de zona y evento a más de 48 h
    WHEN el cliente dueño solicita devolución con Idempotency-Key
    THEN el refund nace REQUESTED, los tickets siguen ISSUED, el inventario sigue SOLD,
         no se emite payments.refund.requested.v1 aún y queda auditoría + idempotencia COMPLETED
    """
    order, _ = await seed_paid_order(db, uow, clock, payment_handler)
    idem = IdempotencyRequest(USER_A, "POST", "/refunds", "idem-1", "hash-1")
    async with uow() as tx:
        await tx.idempotency.begin(idem, clock.now())

    result = await refund_service.request_refund(
        ALICE, order_id=order.order_id, reason="No puedo asistir", idempotency=idem
    )

    assert result.status_code == 201
    assert result.body["status"] == RefundStatus.REQUESTED
    assert result.body["kind"] == RefundKind.CUSTOMER_REQUEST
    assert result.body["order_id"] == str(order.order_id)
    assert all(t.status == TicketStatus.ISSUED for t in db.tickets)
    assert len(db.seat_active) == 2 and db.zone_available[db.zone] == 18
    assert db.events("payments.refund.requested.v1") == []
    assert len(db.refund_audit) == 1 and db.refund_audit[0].action == RefundAuditAction.REQUESTED
    assert db.idempotency[(USER_A, "POST", "/refunds", "idem-1")]["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_solicitud_duplicada_activa_rechaza_409_refund_already_active(
    db, uow, clock, refund_service, payment_handler
):
    order, _ = await seed_paid_order(db, uow, clock, payment_handler)
    await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Motivo 1")

    with pytest.raises(RefundAlreadyActive):
        await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Motivo 2")


@pytest.mark.asyncio
async def test_solicitud_fuera_de_ventana_48h_falla_con_refund_window_closed_y_respeta_updated(
    db, uow, clock, refund_service, payment_handler, catalog_handler
):
    """GIVEN evento a 36 h WHEN solicita devolución THEN RefundWindowClosed; si UpdatedEvent reprograma a +72 h THEN se habilita."""
    order, _ = await seed_paid_order(db, uow, clock, payment_handler, starts_in_hours=36.0)

    with pytest.raises(RefundWindowClosed):
        await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Tarde")

    # Catalog reprograma starts_at a +72 h mediante catalog.event.updated.v1
    updated_payload = envelope_for("catalog.event.updated.v1")["payload"]
    updated_payload["starts_at"] = (clock.now() + timedelta(hours=72)).isoformat()
    updated_env = envelope_for(
        "catalog.event.updated.v1",
        updated_payload,
        occurred_at=(clock.now() + timedelta(minutes=1)).isoformat(),
    )
    await process_event(uow, updated_env, "ticketing.catalog-events", catalog_handler.handle)

    res = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Ahora sí")
    assert res.status_code == 201


@pytest.mark.asyncio
async def test_solicitud_sobre_orden_ajena_inexistente_o_no_paid_y_rol_invalido(
    db, uow, clock, refund_service, payment_handler
):
    order, _ = await seed_paid_order(db, uow, clock, payment_handler)

    with pytest.raises(OrderNotFound):
        await refund_service.request_refund(BOB, order_id=order.order_id)

    with pytest.raises(OrderNotFound):
        await refund_service.request_refund(ALICE, order_id=OrderId.new())

    with pytest.raises(Forbidden):
        await refund_service.request_refund(ADMIN, order_id=order.order_id)

    # Orden pendiente (no PAID)
    hold = await HoldService(uow, clock).create_hold(ALICE, event_id=EVENT, seat_ids=[db.seats[5]], zones=())
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": "pay-pending", "status": "UNKNOWN"})
    pending = await OrderService(uow, payments, clock).create_order(ALICE, hold.hold_id)
    with pytest.raises(OrderNotPaid):
        await refund_service.request_refund(ALICE, order_id=OrderId.parse(pending.body["order_id"]))


# ------------------------------------------------------------------ aprobación, rechazo y lectura
@pytest.mark.asyncio
async def test_admin_aprueba_transiciona_a_in_progress_tickets_outbox_y_rechaza_doble_decision(
    db, uow, clock, refund_service, payment_handler
):
    order, _ = await seed_paid_order(db, uow, clock, payment_handler)
    created = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Cambio de planes")
    refund_id = uuid.UUID(created.body["refund_id"])

    with pytest.raises(Forbidden):
        await refund_service.approve_refund(ALICE, refund_id)

    approved = await refund_service.approve_refund(ADMIN, refund_id, note="Aprobado por soporte")

    assert approved["status"] == RefundStatus.REFUND_IN_PROGRESS
    assert approved["decided_by"] == ADMIN_ID
    assert approved["decision_note"] == "Aprobado por soporte"
    assert approved["version"] == 2
    assert all(t.status == TicketStatus.REFUND_IN_PROGRESS for t in db.tickets)
    assert db.events("payments.refund.requested.v1") == [
        {"payment_id": order.payment_id, "refund_id": str(refund_id), "order_id": str(order.order_id)}
    ]
    assert [a.action for a in db.refund_audit] == [RefundAuditAction.REQUESTED, RefundAuditAction.APPROVED]

    with pytest.raises(RefundInvalidState):
        await refund_service.approve_refund(ADMIN, refund_id)
    with pytest.raises(RefundInvalidState):
        await refund_service.reject_refund(ADMIN, refund_id, reason="Ya está aprobada")


@pytest.mark.asyncio
async def test_admin_rechaza_conserva_tickets_y_permite_resolicitar_con_nuevo_refund_id(
    db, uow, clock, refund_service, payment_handler
):
    order, _ = await seed_paid_order(db, uow, clock, payment_handler)
    first = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Intento 1")
    first_id = uuid.UUID(first.body["refund_id"])

    with pytest.raises(InvalidRequest):
        await refund_service.reject_refund(ADMIN, first_id, reason="   ")

    rejected = await refund_service.reject_refund(ADMIN, first_id, reason="Falta comprobante")
    assert rejected["status"] == RefundStatus.REJECTED
    assert all(t.status == TicketStatus.ISSUED for t in db.tickets)
    assert db.events("payments.refund.requested.v1") == []

    second = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Intento 2")
    assert second.body["refund_id"] != first.body["refund_id"]
    assert second.body["status"] == RefundStatus.REQUESTED


@pytest.mark.asyncio
async def test_aprobacion_concurrente_con_version_desactualizada_lanza_stale_version(
    db, uow, clock, refund_service, payment_handler, monkeypatch
):
    from tests.ticketing.fakes_ticketing import FakeRefundRepository

    order, _ = await seed_paid_order(db, uow, clock, payment_handler)
    created = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Race")
    refund_id = uuid.UUID(created.body["refund_id"])

    original_save = FakeRefundRepository.save

    async def racing_save(self, refund, expected_version=None):
        stored = self._db.refunds[refund.refund_id]
        # Otra transacción ya incrementó la versión antes de este save
        self._db.refunds[refund.refund_id] = stored.approve(order.user_id, clock.now())
        return await original_save(self, refund, expected_version=expected_version)

    monkeypatch.setattr(FakeRefundRepository, "save", racing_save)
    with pytest.raises(StaleVersion):
        await refund_service.approve_refund(ADMIN, refund_id)


@pytest.mark.asyncio
async def test_list_y_get_refunds_aislan_por_cliente_y_paginan_para_admin(
    db, uow, clock, refund_service, payment_handler
):
    o1, _ = await seed_paid_order(db, uow, clock, payment_handler, identity=ALICE, seat_slice=slice(0, 1), zone_qty=0)
    clock.advance(seconds=1)
    o2, _ = await seed_paid_order(db, uow, clock, payment_handler, identity=BOB, seat_slice=slice(1, 2), zone_qty=0)

    r1 = await refund_service.request_refund(ALICE, order_id=o1.order_id, reason="A")
    clock.advance(seconds=1)
    r2 = await refund_service.request_refund(BOB, order_id=o2.order_id, reason="B")

    alice_list = await refund_service.list_refunds(ALICE)
    assert alice_list["total"] == 1 and [i["refund_id"] for i in alice_list["items"]] == [r1.body["refund_id"]]

    admin_page = await refund_service.list_refunds(ADMIN, status=RefundStatus.REQUESTED, page=1, page_size=1)
    assert admin_page["total"] == 2 and len(admin_page["items"]) == 1

    assert (await refund_service.get_refund(ALICE, uuid.UUID(r1.body["refund_id"])))["order_id"] == str(o1.order_id)
    assert (await refund_service.get_refund(ADMIN, uuid.UUID(r2.body["refund_id"])))["order_id"] == str(o2.order_id)

    with pytest.raises(RefundNotFound):
        await refund_service.get_refund(ALICE, uuid.UUID(r2.body["refund_id"]))


# ------------------------------------------------------------------ cierre de Saga en PaymentEventsHandler
@pytest.mark.asyncio
async def test_saga_completed_marca_refunded_libera_inventario_emite_evento_e_invalida_cache(
    db, uow, clock, refund_service, payment_handler, invalidator
):
    order, hold = await seed_paid_order(db, uow, clock, payment_handler)
    created = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="OK")
    refund_id = created.body["refund_id"]
    await refund_service.approve_refund(ADMIN, uuid.UUID(refund_id))

    msg = refund_result_envelope("completed", refund_id, order.payment_id)
    assert await process_event_retrying(uow, msg, "ticketing", payment_handler.handle) is True
    # Redelivery (mismo message_id y otro message_id) es idempotente
    assert await process_event_retrying(uow, msg, "ticketing", payment_handler.handle) is False
    await process_event_retrying(
        uow, refund_result_envelope("completed", refund_id, order.payment_id), "ticketing", payment_handler.handle
    )

    assert db.refunds[uuid.UUID(refund_id)].status == RefundStatus.COMPLETED
    assert db.orders[order.order_id].status == OrderStatus.REFUNDED
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED
    assert all(t.status == TicketStatus.REFUNDED for t in db.tickets)
    assert db.seat_active == {}
    assert db.zone_available[db.zone] == 20
    assert db.events(ORDER_REFUNDED_EVENT) == [
        {
            "refund_id": refund_id,
            "order_id": str(order.order_id),
            "user_id": USER_A,
            "event_id": str(EVENT),
            "payment_id": order.payment_id,
            "kind": RefundKind.CUSTOMER_REQUEST.value,
        }
    ]
    assert (EVENT, ORDER_REFUNDED_EVENT) in invalidator.calls
    assert db.refund_audit[-1].action == RefundAuditAction.COMPLETED


@pytest.mark.asyncio
async def test_saga_failed_restaura_tickets_a_issued_conserva_inventario_loguea_error_y_permite_reintento(
    db, uow, clock, refund_service, payment_handler, caplog
):
    order, hold = await seed_paid_order(db, uow, clock, payment_handler)
    created = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Fallo gateway")
    refund_id = created.body["refund_id"]
    await refund_service.approve_refund(ADMIN, uuid.UUID(refund_id))
    assert all(t.status == TicketStatus.REFUND_IN_PROGRESS for t in db.tickets)

    with caplog.at_level(logging.ERROR, logger="ticketing.payment_events"):
        await process_event_retrying(
            uow,
            refund_result_envelope("failed", refund_id, order.payment_id, reason="BANK_REJECTED"),
            "ticketing",
            payment_handler.handle,
        )

    assert db.refunds[uuid.UUID(refund_id)].status == RefundStatus.FAILED
    assert db.orders[order.order_id].status == OrderStatus.PAID
    assert db.holds[hold.hold_id].status == HoldStatus.SOLD
    assert all(t.status == TicketStatus.ISSUED for t in db.tickets)
    assert len(db.seat_active) == 2 and db.zone_available[db.zone] == 18
    assert db.events(ORDER_REFUNDED_EVENT) == []
    assert any("ALERTA" in r.getMessage() and refund_id in r.getMessage() for r in caplog.records)
    assert db.refund_audit[-1].action == RefundAuditAction.FAILED

    # Se puede volver a solicitar con un nuevo refund_id
    retry = await refund_service.request_refund(ALICE, order_id=order.order_id, reason="Reintento")
    assert retry.body["refund_id"] != refund_id and retry.body["status"] == RefundStatus.REQUESTED


@pytest.mark.asyncio
async def test_pago_tardio_sobre_evento_cancelado_auto_reembolsa_sin_emitir_tickets(
    db, uow, clock, payment_handler
):
    hold = await HoldService(uow, clock).create_hold(ALICE, event_id=EVENT, seat_ids=[db.seats[0]], zones=())
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": "pay-canc", "status": "UNKNOWN"})
    created = await OrderService(uow, payments, clock).create_order(ALICE, hold.hold_id)
    order_id = OrderId.parse(created.body["order_id"])

    async with uow() as tx:
        await tx.catalog.upsert_event_sale(EVENT, EventSaleStatus.CANCELLED, clock.now())

    env = {
        "message_id": str(uuid.uuid4()),
        "type": "payments.payment.succeeded.v1",
        "version": 1,
        "occurred_at": clock.now().isoformat(),
        "trace_id": "t",
        "aggregate_id": "pay-canc",
        "payload": {"payment_id": "pay-canc", "order_id": str(order_id), "amount_minor": 1500, "currency": "ARS"},
    }
    await process_event_retrying(uow, env, "ticketing", payment_handler.handle)

    assert db.orders[order_id].status == OrderStatus.FAILED_LATE_PAYMENT
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED
    assert db.tickets == [] and db.seat_active == {}
    assert len(db.events("payments.refund.requested.v1")) == 1
    assert next(iter(db.refunds.values())).status == RefundStatus.REFUND_IN_PROGRESS


# ------------------------------------------------------------------ cancelación masiva por lotes
@pytest.mark.asyncio
async def test_cancelacion_de_evento_procesa_en_lotes_promueve_requested_y_no_duplica(
    db, uow, clock, refund_service, payment_handler, catalog_handler
):
    """
    GIVEN 5 órdenes PAID (con batch_size=2):
      - orden 0 ya tiene un refund REQUESTED del cliente
      - orden 1 ya tiene un refund REFUND_IN_PROGRESS aprobado
      - órdenes 2, 3 y 4 no tienen refund
    WHEN llega catalog.event.cancelled.v1
    THEN orden 0 se promueve a REFUND_IN_PROGRESS (EVENT_CANCELLED), orden 1 no se duplica,
         órdenes 2-4 reciben refunds EVENT_CANCELLED en lotes, todos los tickets quedan REFUND_IN_PROGRESS
         y en el Outbox hay exactamente 5 solicitudes en total (1 previa + 4 nuevas)
    """
    orders = []
    for idx in range(5):
        o, _ = await seed_paid_order(
            db, uow, clock, payment_handler, identity=ALICE, seat_slice=slice(idx, idx + 1), zone_qty=0
        )
        orders.append(o)

    r0 = await refund_service.request_refund(ALICE, order_id=orders[0].order_id, reason="Previo")
    r1 = await refund_service.request_refund(ALICE, order_id=orders[1].order_id, reason="Ya aprobado")
    await refund_service.approve_refund(ADMIN, uuid.UUID(r1.body["refund_id"]))
    assert len(db.events("payments.refund.requested.v1")) == 1

    cancel_env = envelope_for(
        "catalog.event.cancelled.v1",
        occurred_at=(clock.now() + timedelta(minutes=5)).isoformat(),
    )
    await process_event(uow, cancel_env, "ticketing.catalog-events", catalog_handler.handle)

    assert db.event_sales[EVENT].status == EventSaleStatus.CANCELLED
    assert len(db.refunds) == 5
    promoted = db.refunds[uuid.UUID(r0.body["refund_id"])]
    assert (promoted.status, promoted.kind) == (RefundStatus.REFUND_IN_PROGRESS, RefundKind.EVENT_CANCELLED)
    assert len(db.events("payments.refund.requested.v1")) == 5
    assert all(t.status == TicketStatus.REFUND_IN_PROGRESS for t in db.tickets)
    assert sum(1 for a in db.refund_audit if a.action == RefundAuditAction.AUTO_CANCELLED) == 4

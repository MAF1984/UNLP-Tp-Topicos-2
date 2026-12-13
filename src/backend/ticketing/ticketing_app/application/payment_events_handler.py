import logging
import uuid
from collections.abc import Callable

from ticketing_app.application.availability_cache import AvailabilityCacheInvalidator
from ticketing_app.application.order_failure import fail_order_in
from ticketing_app.application.ports import Clock, EventSaleStatus, UnitOfWork
from ticketing_app.domain.errors import SeatUnavailable, StaleVersion, ZoneSoldOut
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.ids import OrderId
from ticketing_app.domain.order import Order, OrderStatus, PaymentDecision, decide_on_payment_succeeded
from ticketing_app.domain.refund import Refund, RefundAuditAction, RefundAuditEntry, RefundKind, RefundStatus
from ticketing_app.domain.ticket import TicketStatus, issue_tickets

logger = logging.getLogger("ticketing.payment_events")
CONSUMER = "ticketing"
ORDER_REFUNDED_EVENT = "ticketing.order.refunded.v1"


class PaymentEventsHandler:
    """Consumidor de los eventos de Payments (D10 y ADR 008 rev. 2): pago exitoso (a tiempo, tardío, sobre evento
    cancelado o sobre orden final), pago fallido y resultado de reembolsos. Cada mensaje se procesa con `process_event`
    (inbox y efecto en una transacción); un `StaleVersion` se resuelve releyendo."""

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
        *,
        availability_invalidator: AvailabilityCacheInvalidator | None = None,
        on_refund_metric: Callable[[str, str], None] | None = None,
    ):
        self._uow_factory = uow_factory
        self._clock = clock
        self._invalidator = availability_invalidator
        self._on_refund_metric = on_refund_metric

    async def handle(self, uow: UnitOfWork, envelope: dict) -> None:
        handlers = {
            "payments.payment.succeeded.v1": self._on_payment_succeeded,
            "payments.payment.failed.v1": self._on_payment_failed,
            "payments.refund.completed.v1": self._on_refund_completed,
            "payments.refund.failed.v1": self._on_refund_failed,
        }
        handler = handlers.get(envelope["type"])
        if handler is None:
            logger.warning("Evento no soportado ignorado: %s", envelope["type"])
            return
        await handler(uow, envelope["payload"])

    # ------------------------------------------------------------------ pago exitoso (D10)
    async def _on_payment_succeeded(self, uow: UnitOfWork, payload: dict) -> None:
        order_id, payment_id = OrderId.parse(payload["order_id"]), payload["payment_id"]
        order = await uow.orders.get(order_id)
        if order is None:
            logger.warning("Pago exitoso %s de una orden desconocida %s: se ignora", payment_id, order_id)
            return
        hold = await uow.holds.get(order.hold_id)
        if (await uow.orders.get(order_id)).version != order.version:
            raise StaleVersion()

        # ADR 008 rev. 2: si el evento ya se canceló mientras la orden estaba pendiente/expirada, auto-reembolsar
        if order.status in (OrderStatus.PENDING_PAYMENT, OrderStatus.EXPIRED):
            event_sale = await uow.catalog.get_event_sale(hold.event_id)
            if event_sale is not None and event_sale.status == EventSaleStatus.CANCELLED:
                await self._refund_order_on_cancelled_event(uow, order, hold, payment_id)
                return

        recoverable = False
        if order.status == OrderStatus.EXPIRED:  # pago tardío: se intenta readquirir (todo o nada)
            recoverable = await self._try_reacquire(uow, hold)
        decision = decide_on_payment_succeeded(
            order.status,
            hold.status,
            inventory_recoverable=recoverable,
            payment_matches_order=order.payment_id == payment_id,
        )

        if decision == PaymentDecision.CONFIRM:
            await self._confirm(uow, order, hold, payment_id, reacquired=False)
        elif decision == PaymentDecision.REACQUIRE_AND_CONFIRM:
            await self._confirm(uow, order, hold, payment_id, reacquired=True)
        elif decision == PaymentDecision.FAIL_LATE_PAYMENT:
            expected_version = order.version
            order.register_payment(payment_id)
            order.transition_to(OrderStatus.FAILED_LATE_PAYMENT)
            await uow.orders.save(order, expected_version)
            await self._request_refund(
                uow, order, hold, payment_id, "FAILED_LATE_PAYMENT", kind=RefundKind.LATE_PAYMENT
            )
        elif decision == PaymentDecision.REFUND_ONLY:
            logger.warning(
                "Pago exitoso sobre una orden en estado final: orden %s (%s), pago %s; se solicita el reembolso",
                order.order_id,
                order.status,
                payment_id,
            )
            await self._request_refund(
                uow, order, hold, payment_id, f"ORDER_{order.status}", kind=RefundKind.LATE_PAYMENT
            )

    async def _refund_order_on_cancelled_event(
        self, uow: UnitOfWork, order: Order, hold: Hold, payment_id: str
    ) -> None:
        if hold.status == HoldStatus.HELD:
            hold_version = hold.version
            hold.release(hold_version)
            await uow.holds.save(hold, hold_version)
            for strategy in uow.inventory:
                await strategy.release(hold, HoldStatus.RELEASED)
        expected_version = order.version
        order.register_payment(payment_id)
        order.transition_to(OrderStatus.FAILED_LATE_PAYMENT)
        await uow.orders.save(order, expected_version)
        await self._request_refund(
            uow, order, hold, payment_id, "EVENT_CANCELLED", kind=RefundKind.LATE_PAYMENT
        )

    async def _try_reacquire(self, uow: UnitOfWork, hold: Hold) -> bool:
        try:
            async with uow.savepoint():
                for strategy in uow.inventory:
                    await strategy.reacquire(hold, self._clock.now())
        except (SeatUnavailable, ZoneSoldOut):
            return False
        return True

    async def _confirm(self, uow: UnitOfWork, order: Order, hold: Hold, payment_id: str, reacquired: bool) -> None:
        hold_version, order_version = hold.version, order.version
        if reacquired:
            hold.reacquire()
        else:
            hold.mark_sold()
        await uow.holds.save(hold, hold_version)
        if not reacquired:
            for strategy in uow.inventory:
                await strategy.confirm(hold)
        order.register_payment(payment_id)
        order.transition_to(OrderStatus.PAID)
        await uow.orders.save(order, order_version)
        await uow.tickets.add_many(issue_tickets(order.order_id, hold))
        await uow.outbox.add(
            "ticketing.order.paid.v1",
            str(order.order_id),
            {
                "order_id": str(order.order_id),
                "hold_id": str(order.hold_id),
                "payment_id": payment_id,
                "total_minor": order.total.amount_minor,
                "currency": order.total.currency,
                "user_id": str(order.user_id),
                "event_id": str(hold.event_id),
            },
        )

    async def _request_refund(
        self,
        uow: UnitOfWork,
        order: Order,
        hold: Hold,
        payment_id: str,
        reason: str,
        *,
        kind: RefundKind = RefundKind.LATE_PAYMENT,
    ) -> None:
        now = self._clock.now()
        refund = Refund.request_automatic(
            order_id=order.order_id,
            payment_id=payment_id,
            reason=reason,
            kind=kind,
            now=now,
            user_id=order.user_id,
            event_id=hold.event_id,
        )
        if not await uow.refunds.add(refund):
            return
        await uow.outbox.add(
            "payments.refund.requested.v1",
            str(order.order_id),
            {"payment_id": payment_id, "refund_id": str(refund.refund_id), "order_id": str(order.order_id)},
        )

    # ------------------------------------------------------------------ pago fallido
    async def _on_payment_failed(self, uow: UnitOfWork, payload: dict) -> None:
        order = await uow.orders.get(OrderId.parse(payload["order_id"]))
        if order is None or order.status != OrderStatus.PENDING_PAYMENT:
            logger.info("Pago fallido %s ignorado: la orden no está pendiente", payload["payment_id"])
            return
        await fail_order_in(uow, order, "PAYMENT_FAILED", payload.get("reason"))

    # ------------------------------------------------------------------ resultado de reembolsos (ADR 008 rev. 2)
    async def _on_refund_completed(self, uow: UnitOfWork, payload: dict) -> None:
        await self._record_refund_result(uow, payload, completed=True)

    async def _on_refund_failed(self, uow: UnitOfWork, payload: dict) -> None:
        await self._record_refund_result(uow, payload, completed=False)

    async def _record_refund_result(self, uow: UnitOfWork, payload: dict, completed: bool) -> None:
        refund = await uow.refunds.get(uuid.UUID(payload["refund_id"]))
        if refund is None:
            logger.warning("Resultado de un reembolso desconocido %s: se ignora", payload["refund_id"])
            return
        if refund.status != RefundStatus.REFUND_IN_PROGRESS:
            return

        now = self._clock.now()
        expected_version = refund.version
        if completed:
            done = refund.complete()
            await uow.refunds.save(done, expected_version=expected_version)
            await self._complete_inventory_and_order(uow, done, now)
            if self._on_refund_metric is not None:
                self._on_refund_metric(done.status.value, done.kind.value)
            return

        reason = payload.get("reason") or "UNKNOWN"
        failed = refund.fail(reason)
        await uow.refunds.save(failed, expected_version=expected_version)
        if failed.releases_inventory_on_completion:
            # ADR 008 rev. 2: ante fallo definitivo, tickets vuelven a ISSUED y el inventario queda SOLD
            await uow.tickets.set_status_by_order(failed.order_id, TicketStatus.ISSUED)
        await uow.refunds.add_audit(
            RefundAuditEntry.create(
                refund_id=failed.refund_id,
                order_id=failed.order_id,
                actor_id=None,
                actor_role="system",
                action=RefundAuditAction.FAILED,
                now=now,
                note=reason,
            )
        )
        logger.error(
            "ALERTA reembolso fallido definitivo: refund_id=%s order_id=%s kind=%s reason=%s",
            failed.refund_id,
            failed.order_id,
            failed.kind.value,
            reason,
        )
        if self._on_refund_metric is not None:
            self._on_refund_metric(failed.status.value, failed.kind.value)

    async def _complete_inventory_and_order(self, uow: UnitOfWork, refund: Refund, now) -> None:
        await uow.refunds.add_audit(
            RefundAuditEntry.create(
                refund_id=refund.refund_id,
                order_id=refund.order_id,
                actor_id=None,
                actor_role="system",
                action=RefundAuditAction.COMPLETED,
                now=now,
            )
        )
        if not refund.releases_inventory_on_completion:
            return  # LATE_PAYMENT: el inventario ya había sido liberado

        order = await uow.orders.get(refund.order_id)
        if order is None or order.status != OrderStatus.PAID:
            return
        hold = await uow.holds.get(order.hold_id)
        if hold is None:
            return

        # Orden fijo de escritura: hold -> inventario -> orden -> tickets -> outbox
        if hold.status == HoldStatus.SOLD:
            hold_version = hold.version
            hold.release_after_refund()
            await uow.holds.save(hold, hold_version)
            for strategy in uow.inventory:
                await strategy.release_sold(hold)

        order_version = order.version
        order.transition_to(OrderStatus.REFUNDED)
        await uow.orders.save(order, order_version)
        await uow.tickets.set_status_by_order(order.order_id, TicketStatus.REFUNDED)

        await uow.outbox.add(
            ORDER_REFUNDED_EVENT,
            str(order.order_id),
            {
                "refund_id": str(refund.refund_id),
                "order_id": str(order.order_id),
                "user_id": str(order.user_id),
                "event_id": str(hold.event_id),
                "payment_id": refund.payment_id,
                "kind": refund.kind.value,
            },
        )
        if self._invalidator is not None:
            event_id = hold.event_id
            uow.after_commit(lambda: self._invalidator.invalidate(event_id, ORDER_REFUNDED_EVENT))
        logger.info(
            "Reembolso completado e inventario liberado: refund_id=%s order_id=%s event_id=%s",
            refund.refund_id,
            order.order_id,
            hold.event_id,
        )

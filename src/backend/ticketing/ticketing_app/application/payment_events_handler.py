import logging
import uuid
from collections.abc import Callable

from ticketing_app.application.order_failure import fail_order_in
from ticketing_app.application.ports import Clock, UnitOfWork
from ticketing_app.domain.errors import SeatUnavailable, StaleVersion, ZoneSoldOut
from ticketing_app.domain.hold import Hold
from ticketing_app.domain.ids import OrderId
from ticketing_app.domain.order import Order, OrderStatus, PaymentDecision, decide_on_payment_succeeded
from ticketing_app.domain.refund import Refund, RefundStatus
from ticketing_app.domain.ticket import issue_tickets

logger = logging.getLogger("ticketing.payment_events")
CONSUMER = "ticketing"


class PaymentEventsHandler:
    """Consumidor de los eventos de Payments (D10): pago exitoso (a tiempo, tardío o sobre una orden final), pago
    fallido y resultado de reembolsos. Cada mensaje se procesa con `process_event` (inbox y efecto en una transacción);
    un `StaleVersion` se resuelve releyendo (ver `process_event_retrying`)."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork], clock: Clock):
        self._uow_factory = uow_factory
        self._clock = clock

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
        # Lectura consistente: si la orden cambió mientras se leía el hold (READ COMMITTED), se reintenta releyendo.
        if (await uow.orders.get(order_id)).version != order.version:
            raise StaleVersion()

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
            await self._request_refund(uow, order, payment_id, "FAILED_LATE_PAYMENT")
        elif decision == PaymentDecision.REFUND_ONLY:
            logger.warning(
                "Pago exitoso sobre una orden en estado final: orden %s (%s), pago %s; se solicita el reembolso",
                order.order_id, order.status, payment_id,
            )
            await self._request_refund(uow, order, payment_id, f"ORDER_{order.status}")
        # IGNORE: redelivery del pago que ya pagó la orden

    async def _try_reacquire(self, uow: UnitOfWork, hold: Hold) -> bool:
        try:
            async with uow.savepoint():  # si otro cliente tomó algo, se revierte TODO lo readquirido
                for strategy in uow.inventory:
                    await strategy.reacquire(hold, self._clock.now())
        except (SeatUnavailable, ZoneSoldOut):
            return False
        return True

    async def _confirm(self, uow: UnitOfWork, order: Order, hold: Hold, payment_id: str, reacquired: bool) -> None:
        # Orden de escritura fijo: hold -> líneas -> orden, el mismo que usa la expiración, para no provocar deadlocks.
        hold_version, order_version = hold.version, order.version
        if reacquired:
            hold.reacquire()  # el inventario ya quedó SOLD en la readquisición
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
                "order_id": str(order.order_id), "hold_id": str(order.hold_id), "payment_id": payment_id,
                "total_minor": order.total.amount_minor, "currency": order.total.currency,
                "user_id": str(order.user_id), "event_id": str(hold.event_id),
            },
        )

    @staticmethod
    async def _request_refund(uow: UnitOfWork, order: Order, payment_id: str, reason: str) -> None:
        refund = Refund.request(order.order_id, payment_id, reason)  # refund_id determinístico a partir de la orden
        if not await uow.refunds.add(refund):
            return  # ya se solicitó: una redelivery no genera un segundo reembolso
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

    # ------------------------------------------------------------------ resultado de reembolsos (10.9)
    async def _on_refund_completed(self, uow: UnitOfWork, payload: dict) -> None:
        await self._record_refund_result(uow, payload, completed=True)

    async def _on_refund_failed(self, uow: UnitOfWork, payload: dict) -> None:
        await self._record_refund_result(uow, payload, completed=False)

    @staticmethod
    async def _record_refund_result(uow: UnitOfWork, payload: dict, completed: bool) -> None:
        """Solo registra el resultado en `refund`: no toca la orden ni el inventario. Idempotente."""
        refund = await uow.refunds.get(uuid.UUID(payload["refund_id"]))
        if refund is None:
            logger.warning("Resultado de un reembolso desconocido %s: se ignora", payload["refund_id"])
            return
        if refund.status != RefundStatus.REQUESTED:
            return
        await uow.refunds.save(refund.complete() if completed else refund.fail(payload.get("reason") or "UNKNOWN"))

import logging
from collections.abc import Callable
from dataclasses import dataclass

from app.application.ports import Clock, IdempotencyRequest, PaymentsClient, UnitOfWork
from app.domain.errors import HoldExpired, HoldNotFound, PaymentsCallFailed, PaymentsRejected
from app.domain.hold import HoldStatus
from app.domain.identity import Identity
from app.domain.ids import HoldId, OrderId, UserId
from app.domain.order import Order, OrderStatus

logger = logging.getLogger("ticketing.orders")


@dataclass(frozen=True)
class OrderCreated:
    """Respuesta de POST /orders: siempre 202 con la orden PENDING_PAYMENT (D7)."""

    status_code: int
    body: dict


class OrderService:
    """Crea la orden y arranca el pago (D7). La orden solo cambia de estado después, por eventos."""

    def __init__(self, uow_factory: Callable[[], UnitOfWork], payments: PaymentsClient, clock: Clock):
        self._uow_factory = uow_factory
        self._payments = payments
        self._clock = clock

    async def create_order(
        self, identity: Identity, hold_id: HoldId, idempotency: IdempotencyRequest | None = None
    ) -> OrderCreated:
        # 1) El breaker se consulta ANTES de persistir: abierto => PaymentsUnavailable, sin efectos (fail closed).
        await self._payments.ensure_available()

        # 2) Una sola transacción corta: orden + extensión única del hold + clave de idempotencia completada.
        now = self._clock.now()
        async with self._uow_factory() as uow:
            hold = await uow.holds.get(hold_id)
            if hold is None or str(hold.user_id) != identity.user_id:
                raise HoldNotFound()
            if hold.status == HoldStatus.EXPIRED:
                raise HoldExpired()
            if hold.status != HoldStatus.HELD:
                raise HoldNotFound()  # liberado o vendido: ya no es una retención activa

            expected_version = hold.version
            hold.extend(now)  # HoldExpired / HoldAlreadyExtended
            await uow.holds.save(hold, expected_version)

            # El total sale de la copia del precio del hold, no del catálogo vigente (D4).
            order = Order.create(OrderId.new(), hold.hold_id, UserId.parse(identity.user_id), hold.price())
            order.payment_attempts = 1  # el intento inicial a Payments queda contado
            await uow.orders.add(order)

            body = {
                "order_id": str(order.order_id),
                "hold_id": str(order.hold_id),
                "status": order.status.value,
                "total_minor": order.total.amount_minor,
                "currency": order.total.currency,
                "version": order.version,
            }
            if idempotency is not None:
                await uow.idempotency.complete(idempotency, 202, body, now)

        # 3) La llamada a Payments va fuera de toda transacción, con Idempotency-Key = order_id.
        await self._request_payment(order)
        return OrderCreated(status_code=202, body=body)

    async def _request_payment(self, order: Order) -> None:
        try:
            result = await self._payments.create_payment(
                order_id=str(order.order_id), amount_minor=order.total.amount_minor, currency=order.total.currency
            )
        except PaymentsRejected as error:
            # Payments respondió 4xx: el rechazo es DEFINITIVO (reintentar con la misma clave no cambiaría nada).
            detail = f"{error.status} {error.upstream_code}".strip() if error.upstream_code else str(error.status)
            await self._fail_order(order.order_id, "PAYMENTS_REJECTED", detail)
            return
        except PaymentsCallFailed:
            # Falla transitoria (timeout, conexión, 5xx): la orden sigue PENDING_PAYMENT y la resuelve la saga
            # (reintento acotado o expiración).
            logger.warning("Falló la llamada a Payments", extra={"order_id": str(order.order_id)})
            return

        async with self._uow_factory() as uow:
            stored = await uow.orders.get(order.order_id)
            expected_version = stored.version
            stored.register_payment(result["payment_id"])  # el estado NO cambia: solo lo hacen los eventos
            await uow.orders.save(stored, expected_version)

    async def _fail_order(self, order_id: OrderId, reason: str, detail: str) -> None:
        """Orden FAILED con motivo, hold liberado (si sigue HELD) y evento `ticketing.order.failed.v1`."""
        async with self._uow_factory() as uow:
            order = await uow.orders.get(order_id)
            if order is None or order.status != OrderStatus.PENDING_PAYMENT:
                return
            expected_version = order.version
            order.fail(reason, detail)
            await uow.orders.save(order, expected_version)
            hold = await uow.holds.get(order.hold_id)
            if hold is not None and hold.status == HoldStatus.HELD:
                hold_version = hold.version
                hold.release(hold_version)
                await uow.holds.save(hold, hold_version)
                for strategy in uow.inventory:
                    await strategy.release(hold, HoldStatus.RELEASED)
            await uow.outbox.add(
                "ticketing.order.failed.v1",
                str(order_id),
                {"order_id": str(order_id), "hold_id": str(order.hold_id), "reason": reason, "detail": detail},
            )
        logger.warning("Orden %s fallida: %s (%s)", order_id, reason, detail)

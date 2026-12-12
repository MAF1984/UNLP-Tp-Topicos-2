import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from ticketing_app.application.order_failure import fail_pending_order
from ticketing_app.application.ports import Clock, IdempotencyRequest, OrderSummary, PaymentsClient, UnitOfWork
from ticketing_app.domain.errors import (
    HoldExpired,
    HoldNotFound,
    OrderNotFound,
    PaymentsCallFailed,
    PaymentsRejected,
    PaymentsUnavailable,
    StaleVersion,
)
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, OrderId, UserId
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.payment_retry import retry_delay_s
from ticketing_app.domain.ticket import Ticket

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
            order.start_first_payment_attempt(now)  # cuenta el intento inicial y lo protege con un lease de 15 s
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
            await fail_pending_order(self._uow_factory, order.order_id, "PAYMENTS_REJECTED", detail)
            return
        except PaymentsUnavailable as error:
            # El breaker se abrió entre la consulta previa y la llamada: no se consumió un intento real de Payments.
            async with self._uow_factory() as uow:
                await uow.orders.release_payment_attempt(
                    order.order_id, self._clock.now() + timedelta(seconds=error.retry_after)
                )
            return
        except PaymentsCallFailed:
            # Falla transitoria (timeout, conexión, 5xx): la orden sigue PENDING_PAYMENT y la resuelve la saga
            # (reintento acotado o expiración). El primer reintento queda a 2 s ±25 % (el lease ya no rige).
            logger.warning("Falló la llamada a Payments", extra={"order_id": str(order.order_id)})
            delay = retry_delay_s(attempts_made=1)
            async with self._uow_factory() as uow:
                await uow.orders.schedule_payment_retry(order.order_id, self._clock.now() + timedelta(seconds=delay))
            return

        for _ in range(3):  # un StaleVersion (p. ej. el reintento guardó a la vez) se resuelve releyendo la orden
            try:
                async with self._uow_factory() as uow:
                    stored = await uow.orders.get(order.order_id)
                    expected_version = stored.version
                    stored.register_payment(result["payment_id"])  # el estado NO cambia: solo lo hacen los eventos
                    await uow.orders.save(stored, expected_version)
                return
            except StaleVersion:
                continue

    async def list_orders(
        self, identity: Identity, status: OrderStatus | None, page: int, page_size: int
    ) -> tuple[list[OrderSummary], int]:
        """Las órdenes del propio cliente, más recientes primero, y el total que cumple el filtro."""
        async with self._uow_factory() as uow:
            return await uow.orders.list_by_user(UserId.parse(identity.user_id), status, page, page_size)

    async def get_order(self, identity: Identity, order_id: OrderId) -> tuple[Order, list[Ticket]]:
        """La orden y sus tickets, solo para su dueño (si no, OrderNotFound)."""
        async with self._uow_factory() as uow:
            order = await uow.orders.get(order_id)
            if order is None or str(order.user_id) != identity.user_id:
                raise OrderNotFound()
            return order, await uow.tickets.list_by_order(order_id)

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import reduce

from app.application.ports import Clock, IdempotencyRequest, PaymentsClient, UnitOfWork
from app.domain.errors import HoldExpired, HoldNotFound, PaymentsCallFailed
from app.domain.hold import HoldStatus
from app.domain.identity import Identity
from app.domain.ids import HoldId, OrderId, UserId
from app.domain.order import Order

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

            prices = [await strategy.price(hold) for strategy in uow.inventory]
            total = reduce(lambda a, b: a + b, prices)
            order = Order.create(OrderId.new(), hold.hold_id, UserId.parse(identity.user_id), total)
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
        except PaymentsCallFailed:
            # La orden ya existe y sigue PENDING_PAYMENT: la resuelve la saga (reintento acotado o expiración).
            logger.warning("Falló la llamada a Payments", extra={"order_id": str(order.order_id)})
            return

        async with self._uow_factory() as uow:
            stored = await uow.orders.get(order.order_id)
            expected_version = stored.version
            stored.register_payment(result["payment_id"])  # el estado NO cambia: solo lo hacen los eventos
            await uow.orders.save(stored, expected_version)

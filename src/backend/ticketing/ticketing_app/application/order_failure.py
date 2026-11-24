import logging
from collections.abc import Callable

from ticketing_app.application.ports import UnitOfWork
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.ids import OrderId
from ticketing_app.domain.order import Order, OrderStatus

logger = logging.getLogger("ticketing.orders")


async def fail_order_in(uow: UnitOfWork, order: Order, reason: str, detail: str | None = None) -> None:
    """Dentro de la transacción actual: orden PENDING_PAYMENT -> FAILED con motivo, hold liberado (si sigue HELD) con su
    inventario, y `ticketing.order.failed.v1` por Outbox."""
    # Orden de escritura fijo: hold -> líneas -> orden (el mismo que la expiración), para no provocar deadlocks.
    hold = await uow.holds.get(order.hold_id)
    if hold is not None and hold.status == HoldStatus.HELD:
        hold_version = hold.version
        hold.release(hold_version)
        await uow.holds.save(hold, hold_version)
        for strategy in uow.inventory:
            await strategy.release(hold, HoldStatus.RELEASED)
    expected_version = order.version
    order.fail(reason, detail)
    await uow.orders.save(order, expected_version)
    await uow.outbox.add(
        "ticketing.order.failed.v1",
        str(order.order_id),
        {"order_id": str(order.order_id), "hold_id": str(order.hold_id), "reason": reason, "detail": detail},
    )


async def fail_pending_order(
    uow_factory: Callable[[], UnitOfWork], order_id: OrderId, reason: str, detail: str | None = None
) -> bool:
    """Una transacción que falla la orden pendiente (ver `fail_order_in`). Lo usan el alta de la orden y el reintento
    ante un rechazo definitivo de Payments (D7). Devuelve False si la orden ya no estaba pendiente."""
    async with uow_factory() as uow:
        order = await uow.orders.get(order_id)
        if order is None or order.status != OrderStatus.PENDING_PAYMENT:
            return False
        await fail_order_in(uow, order, reason, detail)
    logger.warning("Orden %s fallida: %s (%s)", order_id, reason, detail)
    return True

from dataclasses import dataclass
from enum import StrEnum

from app.domain.errors import InvalidTransition, UnhandledPaymentState
from app.domain.hold import HoldStatus
from app.domain.ids import HoldId, OrderId, UserId
from app.domain.money import Money


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    FAILED_LATE_PAYMENT = "FAILED_LATE_PAYMENT"


_S = OrderStatus
_ALLOWED = {
    _S.PENDING_PAYMENT: {_S.PAID, _S.FAILED, _S.EXPIRED, _S.FAILED_LATE_PAYMENT},
    # EXPIRED admite solo el pago tardío (D10): readquirir → PAID o reembolsar → FAILED_LATE_PAYMENT.
    _S.EXPIRED: {_S.PAID, _S.FAILED_LATE_PAYMENT},
    _S.PAID: set(),
    _S.FAILED: set(),
    _S.FAILED_LATE_PAYMENT: set(),
}


def transition_order(current: OrderStatus, target: OrderStatus) -> OrderStatus:
    if target not in _ALLOWED[current]:
        raise InvalidTransition(f"Orden: {current} → {target} no está permitido")
    return target


@dataclass
class Order:
    order_id: OrderId
    hold_id: HoldId
    user_id: UserId
    total: Money
    status: OrderStatus = OrderStatus.PENDING_PAYMENT
    payment_id: str | None = None
    payment_attempts: int = 0
    version: int = 1

    @classmethod
    def create(cls, order_id: OrderId, hold_id: HoldId, user_id: UserId, total: Money) -> "Order":
        return cls(order_id, hold_id, user_id, total)

    def transition_to(self, target: OrderStatus) -> None:
        self.status = transition_order(self.status, target)
        self.version += 1

    def register_payment(self, payment_id: str) -> None:
        """Guarda el payment_id una sola vez (idempotente ante el mismo valor)."""
        if self.payment_id == payment_id:
            return
        if self.payment_id is not None or self.status != OrderStatus.PENDING_PAYMENT:
            raise InvalidTransition("La orden ya tiene otro pago registrado o dejó de estar pendiente")
        self.payment_id = payment_id
        self.version += 1


class PaymentDecision(StrEnum):
    CONFIRM = "CONFIRM"  # hold SOLD, orden PAID, tickets
    REACQUIRE_AND_CONFIRM = "REACQUIRE_AND_CONFIRM"  # readquirir asiento/cupo, orden PAID
    FAIL_LATE_PAYMENT = "FAIL_LATE_PAYMENT"  # FAILED_LATE_PAYMENT, refund REQUESTED
    IGNORE = "IGNORE"  # redelivery idempotente


def decide_on_payment_succeeded(
    order_status: OrderStatus, hold_status: HoldStatus, inventory_recoverable: bool
) -> PaymentDecision:
    """Tabla de D10 ante `payments.payment.succeeded.v1`. Función pura: no consulta la hora ni la base.

    `inventory_recoverable` solo importa con la orden EXPIRED: indica si el asiento o cupo se puede readquirir.
    """
    if order_status in (OrderStatus.PAID, OrderStatus.FAILED_LATE_PAYMENT):
        return PaymentDecision.IGNORE
    if order_status == OrderStatus.PENDING_PAYMENT and hold_status == HoldStatus.HELD:
        return PaymentDecision.CONFIRM
    if order_status == OrderStatus.EXPIRED:
        return PaymentDecision.REACQUIRE_AND_CONFIRM if inventory_recoverable else PaymentDecision.FAIL_LATE_PAYMENT
    raise UnhandledPaymentState(f"Pago exitoso con orden {order_status} y hold {hold_status}")

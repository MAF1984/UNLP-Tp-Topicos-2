from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ticketing_app.domain.errors import InvalidTransition, UnhandledPaymentState
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.ids import HoldId, OrderId, UserId
from ticketing_app.domain.money import Money
from ticketing_app.domain.payment_retry import LEASE_SECONDS


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    FAILED_LATE_PAYMENT = "FAILED_LATE_PAYMENT"
    REFUNDED = "REFUNDED"


_S = OrderStatus
_ALLOWED = {
    _S.PENDING_PAYMENT: {_S.PAID, _S.FAILED, _S.EXPIRED, _S.FAILED_LATE_PAYMENT},
    # EXPIRED admite solo el pago tardío (D10): readquirir → PAID o reembolsar → FAILED_LATE_PAYMENT.
    _S.EXPIRED: {_S.PAID, _S.FAILED_LATE_PAYMENT},
    _S.PAID: {_S.REFUNDED},
    _S.FAILED: set(),
    _S.FAILED_LATE_PAYMENT: set(),
    _S.REFUNDED: set(),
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
    failure_reason: str | None = None  # motivo si la orden terminó FAILED (p. ej. PAYMENTS_REJECTED)
    failure_detail: str | None = None
    next_payment_attempt_at: datetime | None = None  # próximo reintento del inicio de pago (o fin del lease)

    @classmethod
    def create(cls, order_id: OrderId, hold_id: HoldId, user_id: UserId, total: Money) -> "Order":
        return cls(order_id, hold_id, user_id, total)

    def transition_to(self, target: OrderStatus) -> None:
        self.status = transition_order(self.status, target)
        self.version += 1

    def start_first_payment_attempt(self, now: datetime) -> None:
        """Cuenta el intento inicial a Payments y lo protege con un lease (sin reintento mientras está en vuelo)."""
        self.payment_attempts = 1
        self.next_payment_attempt_at = now + timedelta(seconds=LEASE_SECONDS)

    def fail(self, reason: str, detail: str | None = None) -> None:
        """PENDING_PAYMENT → FAILED registrando el motivo (estado final)."""
        self.transition_to(OrderStatus.FAILED)
        self.failure_reason, self.failure_detail = reason, detail

    def register_payment(self, payment_id: str) -> None:
        """Guarda el payment_id una sola vez (idempotente); también en una orden EXPIRED (pago tardío)."""
        if self.payment_id == payment_id:
            return
        if self.payment_id is not None or self.status not in (OrderStatus.PENDING_PAYMENT, OrderStatus.EXPIRED):
            raise InvalidTransition("La orden ya tiene otro pago registrado o dejó de estar pendiente")
        self.payment_id = payment_id
        self.version += 1


class PaymentDecision(StrEnum):
    CONFIRM = "CONFIRM"  # hold SOLD, orden PAID, tickets
    REACQUIRE_AND_CONFIRM = "REACQUIRE_AND_CONFIRM"  # readquirir asiento/cupo, orden PAID
    FAIL_LATE_PAYMENT = "FAIL_LATE_PAYMENT"  # orden FAILED_LATE_PAYMENT + reembolso
    REFUND_ONLY = "REFUND_ONLY"  # orden en estado final: sin cambios, solo reembolso + log
    IGNORE = "IGNORE"  # redelivery del propio pago de una orden PAID


_FINAL = {OrderStatus.PAID, OrderStatus.FAILED, OrderStatus.FAILED_LATE_PAYMENT, OrderStatus.REFUNDED}


def decide_on_payment_succeeded(
    order_status: OrderStatus,
    hold_status: HoldStatus,
    inventory_recoverable: bool,
    payment_matches_order: bool = False,
) -> PaymentDecision:
    """Tabla de D10 ante `payments.payment.succeeded.v1`. Función pura: no consulta la hora ni la base.

    - `inventory_recoverable` solo importa con la orden EXPIRED: si el asiento o cupo se puede readquirir.
    - `payment_matches_order`: el `payment_id` entrante es el que ya confirmó la orden. Solo evita reembolsar
      el pago legítimo de una orden PAID ante una redelivery.
    En estado final la orden no cambia: se decide un reembolso (el que llama lo registra y loguea
    `order_id` y `payment_id`); nunca se ignora ni se lanza excepción.
    """
    if order_status == OrderStatus.PAID and payment_matches_order:
        return PaymentDecision.IGNORE
    if order_status in _FINAL:
        return PaymentDecision.REFUND_ONLY
    if order_status == OrderStatus.PENDING_PAYMENT and hold_status == HoldStatus.HELD:
        return PaymentDecision.CONFIRM
    if order_status == OrderStatus.EXPIRED:
        return PaymentDecision.REACQUIRE_AND_CONFIRM if inventory_recoverable else PaymentDecision.FAIL_LATE_PAYMENT
    raise UnhandledPaymentState(f"Pago exitoso con orden {order_status} y hold {hold_status}")

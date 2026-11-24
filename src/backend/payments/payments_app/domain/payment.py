import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from payments_app.domain.errors import InvalidTransition
from payments_app.domain.money import Money


class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    REFUNDED = "REFUNDED"


_S = PaymentStatus
_ALLOWED = {
    _S.PENDING: {_S.SUCCEEDED, _S.FAILED, _S.UNKNOWN},
    _S.UNKNOWN: {_S.SUCCEEDED, _S.FAILED},
    _S.SUCCEEDED: {_S.REFUNDED},
    _S.FAILED: set(),
    _S.REFUNDED: set(),
}


def transition_payment(current: PaymentStatus, target: PaymentStatus) -> PaymentStatus:
    """D11: PENDING→SUCCEEDED|FAILED|UNKNOWN, UNKNOWN→SUCCEEDED|FAILED y SUCCEEDED→REFUNDED."""
    if target not in _ALLOWED[current]:
        raise InvalidTransition(f"Pago: {current} → {target} no está permitido")
    return target


@dataclass
class Payment:
    order_id: uuid.UUID
    amount: Money
    idempotency_key: str
    request_hash: str
    payment_id: uuid.UUID = field(default_factory=uuid.uuid4)
    status: PaymentStatus = PaymentStatus.PENDING
    gateway_ref: str | None = None
    version: int = 1

    @classmethod
    def create(cls, order_id: uuid.UUID, amount: Money, idempotency_key: str, request_hash: str) -> "Payment":
        if amount.amount_minor <= 0:
            raise ValueError("El importe de un pago debe ser positivo")
        return cls(order_id=order_id, amount=amount, idempotency_key=idempotency_key, request_hash=request_hash)

    def transition_to(self, target: PaymentStatus, gateway_ref: str | None = None) -> None:
        self.status = transition_payment(self.status, target)
        if gateway_ref is not None:
            self.gateway_ref = gateway_ref
        self.version += 1

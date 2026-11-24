import uuid
from dataclasses import dataclass, replace
from enum import StrEnum

from ticketing_app.domain.errors import InvalidTransition
from ticketing_app.domain.ids import OrderId

REFUND_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "urn:ticketera:ticketing:refund")


class RefundStatus(StrEnum):
    REQUESTED = "REQUESTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


def refund_id_for(order_id: OrderId) -> uuid.UUID:
    """`uuid5(NAMESPACE, order_id)`: una redelivery no genera un segundo reembolso (D10)."""
    return uuid.uuid5(REFUND_NAMESPACE, str(order_id))


@dataclass(frozen=True)
class Refund:
    refund_id: uuid.UUID
    order_id: OrderId
    payment_id: str
    status: RefundStatus
    reason: str

    @classmethod
    def request(cls, order_id: OrderId, payment_id: str, reason: str) -> "Refund":
        return cls(refund_id_for(order_id), order_id, payment_id, RefundStatus.REQUESTED, reason)

    def _resolve(self, status: RefundStatus, reason: str) -> "Refund":
        if self.status != RefundStatus.REQUESTED:
            raise InvalidTransition(f"Refund {self.status}: ya tiene resultado")
        return replace(self, status=status, reason=reason)

    def complete(self) -> "Refund":
        return self._resolve(RefundStatus.COMPLETED, self.reason)

    def fail(self, reason: str) -> "Refund":
        return self._resolve(RefundStatus.FAILED, reason)

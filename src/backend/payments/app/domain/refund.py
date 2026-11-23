import uuid
from dataclasses import dataclass, replace
from enum import StrEnum

from app.domain.errors import InvalidTransition


class RefundStatus(StrEnum):
    REQUESTED = "REQUESTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Refund:
    """Reembolso identificado por el `refund_id` determinístico que genera Ticketing (D10)."""

    refund_id: uuid.UUID
    payment_id: uuid.UUID
    status: RefundStatus = RefundStatus.REQUESTED
    reason: str | None = None

    @classmethod
    def request(cls, refund_id: uuid.UUID, payment_id: uuid.UUID) -> "Refund":
        return cls(refund_id=refund_id, payment_id=payment_id)

    def _resolve(self, status: RefundStatus, reason: str | None) -> "Refund":
        if self.status != RefundStatus.REQUESTED:
            raise InvalidTransition(f"Refund {self.status}: ya tiene resultado")
        return replace(self, status=status, reason=reason)

    def complete(self) -> "Refund":
        return self._resolve(RefundStatus.COMPLETED, None)

    def fail(self, reason: str) -> "Refund":
        return self._resolve(RefundStatus.FAILED, reason)

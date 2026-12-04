import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from payments_app.domain.errors import InvalidTransition


class RefundStatus(StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Refund:
    """Reembolso identificado por el `refund_id` determinístico que genera Ticketing (D10)."""

    refund_id: uuid.UUID
    payment_id: uuid.UUID
    status: RefundStatus = RefundStatus.PENDING
    reason: str | None = None
    attempts: int = 0  # llamadas a la pasarela que fallaron o no respondieron
    next_attempt_at: datetime | None = None  # None: todavía sin intentos (rige el tiempo de gracia)

    @classmethod
    def request(cls, refund_id: uuid.UUID, payment_id: uuid.UUID) -> "Refund":
        return cls(refund_id=refund_id, payment_id=payment_id)

    def _resolve(self, status: RefundStatus, reason: str | None) -> "Refund":
        if self.status != RefundStatus.PENDING:
            raise InvalidTransition(f"Refund {self.status}: ya tiene resultado")
        return replace(self, status=status, reason=reason)

    def complete(self) -> "Refund":
        return self._resolve(RefundStatus.COMPLETED, None)

    def fail(self, reason: str) -> "Refund":
        return self._resolve(RefundStatus.FAILED, reason)

    def after_failed_attempt(self, now: datetime, base_s: float, cap_s: float) -> "Refund":
        """Registra un intento fallido y programa el próximo con backoff exponencial: base * 2^(n-1), con techo."""
        if self.status != RefundStatus.PENDING:
            raise InvalidTransition(f"Refund {self.status}: ya tiene resultado")
        attempts = self.attempts + 1
        delay = min(cap_s, base_s * 2 ** (attempts - 1))
        return replace(self, attempts=attempts, next_attempt_at=now + timedelta(seconds=delay))

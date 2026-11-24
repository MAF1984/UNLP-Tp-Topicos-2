import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from payments_app.domain.models import ComponentStatus
from payments_app.domain.payment import Payment
from payments_app.domain.refund import Refund


class InfrastructureHealthPort(ABC):
    """Puerto de salida para sondear componentes de infraestructura."""

    @abstractmethod
    async def check_postgres(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_rabbitmq(self) -> ComponentStatus:
        pass


class Clock(ABC):
    """Puerto de tiempo inyectable: el dominio nunca llama a datetime.now() directamente."""

    @abstractmethod
    def now(self) -> datetime:
        """Instante actual, con zona horaria UTC."""


# --------------------------------------------------------------------------- pasarela (D11)
class GatewayStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    PENDING = "PENDING"


@dataclass(frozen=True)
class ChargeResult:
    status: GatewayStatus
    gateway_ref: str | None = None


@dataclass(frozen=True)
class RefundResult:
    success: bool
    reason: str | None = None


class PaymentGatewayPort(ABC):
    """Pasarela de pagos abstracta; el adaptador mock es configurable y el real se agregaría sin tocar el dominio."""

    @abstractmethod
    async def charge(self, *, idempotency_key: str, amount_minor: int, currency: str) -> ChargeResult:
        """Cobra. La misma clave nunca suma un segundo cobro."""

    @abstractmethod
    async def lookup(self, idempotency_key: str) -> ChargeResult | None:
        """Consulta el resultado de un cobro por su clave (None si la pasarela no lo conoce)."""

    @abstractmethod
    async def refund(self, *, refund_id: str, idempotency_key: str, amount_minor: int) -> RefundResult:
        """Reembolsa. `refund_id` es la clave de idempotencia del reembolso."""


# --------------------------------------------------------------------------- repositorios
class PaymentRepository(ABC):
    @abstractmethod
    async def add_if_absent(self, payment: Payment) -> bool:
        """INSERT ... ON CONFLICT (idempotency_key) DO NOTHING: False si la clave ya existía."""

    @abstractmethod
    async def get(self, payment_id: uuid.UUID) -> Payment | None: ...

    @abstractmethod
    async def get_by_key(self, idempotency_key: str) -> Payment | None: ...

    @abstractmethod
    async def save(self, payment: Payment, expected_version: int) -> None:
        """Lock optimista por version (StaleVersion)."""

    @abstractmethod
    async def list_unknown(self, limit: int) -> list[Payment]: ...


class RefundRepository(ABC):
    @abstractmethod
    async def add(self, refund: Refund) -> bool:
        """ON CONFLICT DO NOTHING: False si el refund_id ya existía o si el pago ya tiene otro refund no FAILED
        (índice único parcial por `payment_id`)."""

    @abstractmethod
    async def get(self, refund_id: uuid.UUID, for_update: bool = False) -> Refund | None:
        """`for_update` bloquea la fila hasta el fin de la transacción: dos instancias no resuelven el mismo refund."""

    @abstractmethod
    async def save(self, refund: Refund) -> None: ...

    @abstractmethod
    async def list_due(self, now: datetime, grace: timedelta, limit: int) -> list[Refund]:
        """Refunds PENDING a retomar: los que ya tuvieron un intento fallido cuyo `next_attempt_at` venció, y los que
        todavía no tuvieron ninguno y llevan más que el tiempo de gracia (los recientes pueden estar en vuelo)."""


class WebhookEventRepository(ABC):
    @abstractmethod
    async def register(self, event_id: str, now: datetime) -> bool:
        """Deduplicación por event_id del proveedor: False si ya se había recibido."""


# --------------------------------------------------------------------------- eventos confiables (D9)
@dataclass(frozen=True)
class OutboxMessage:
    message_id: str
    type: str
    version: int
    aggregate_id: str
    occurred_at: datetime
    trace_id: str
    payload: dict
    attempts: int = 0

    def to_envelope(self) -> dict:
        return {
            "message_id": self.message_id,
            "type": self.type,
            "version": self.version,
            "occurred_at": self.occurred_at.isoformat(),
            "trace_id": self.trace_id,
            "aggregate_id": self.aggregate_id,
            "payload": self.payload,
        }


class Outbox(ABC):
    @abstractmethod
    async def add(self, event_type: str, aggregate_id: str, payload: dict) -> None:
        """Registra el evento en la misma transacción que el cambio de estado."""

    @abstractmethod
    async def claim_pending(self, limit: int) -> list[OutboxMessage]: ...

    @abstractmethod
    async def mark_published(self, message_id: str, now: datetime) -> None: ...

    @abstractmethod
    async def record_failure(self, message_id: str, error: str) -> None: ...


class InboxGuard(ABC):
    @abstractmethod
    async def first_time(self, message_id: str, consumer: str) -> bool: ...


class EventPublisher(ABC):
    @abstractmethod
    async def publish(self, message: OutboxMessage) -> None: ...


class UnitOfWork(ABC):
    """Transacción corta. Expone los repositorios y el Outbox ligados a ella."""

    payments: PaymentRepository
    refunds: RefundRepository
    webhooks: WebhookEventRepository
    outbox: Outbox
    inbox: InboxGuard

    async def __aenter__(self) -> "UnitOfWork":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            await self.commit()
        else:
            await self.rollback()

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...

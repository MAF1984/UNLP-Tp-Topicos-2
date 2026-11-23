import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from starlette.requests import Request

from app.domain.hold import Hold, HoldStatus
from app.domain.identity import Identity
from app.domain.ids import HoldId, OrderId, SeatId, ZoneId
from app.domain.models import ComponentStatus
from app.domain.order import Order
from app.domain.refund import Refund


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


class IdentityPort(ABC):
    """Puerto de identidad (D2). El runtime lo implementará leyendo los headers del Gateway."""

    @abstractmethod
    def current(self, request: Request) -> Identity:
        """Identidad del request; lanza error de autenticación si no hay."""


# --------------------------------------------------------------------------- inventario (ADR 011)
@dataclass(frozen=True)
class PriceQuote:
    """Precios unitarios (por id de asiento o de zona, como texto) y moneda, tomados del catálogo."""

    currency: str
    unit_prices: Mapping[str, int]


class InventoryStrategy(ABC):
    """Reserva, confirma o libera inventario de un hold. Cada estrategia atiende solo su parte del hold
    (asientos o zonas) y no hace nada si el hold no la incluye: el caso de uso no distingue la modalidad."""

    @abstractmethod
    async def reserve(self, hold: Hold, now: datetime) -> None:
        """Retiene el inventario. Todo o nada. Lanza SeatNotFound, SeatUnavailable o ZoneSoldOut."""

    @abstractmethod
    async def confirm(self, hold: Hold) -> None:
        """HELD -> SOLD."""

    @abstractmethod
    async def release(self, hold: Hold, final_status: HoldStatus) -> None:
        """HELD -> RELEASED o EXPIRED, restituyendo el cupo de zona."""

    @abstractmethod
    async def quote(
        self, event_id: uuid.UUID, seat_ids: Sequence[SeatId], zones: Sequence[tuple[ZoneId, int]]
    ) -> "PriceQuote":
        """Precio unitario vigente en la proyección de Catalog para la parte que atiende esta estrategia
        (vacío si el pedido no la incluye). Solo se usa al crear el hold: el total posterior sale de la copia.
        Lanza SeatNotFound o ZoneNotFound."""


class SeatInventory(InventoryStrategy, ABC):
    """Asientos numerados: asignación única activa por (evento, asiento)."""


class ZoneInventory(InventoryStrategy, ABC):
    """Zonas generales: decremento atómico condicional del cupo."""


# --------------------------------------------------------------------------- repositorios
class HoldRepository(ABC):
    @abstractmethod
    async def add(self, hold: Hold) -> None: ...

    @abstractmethod
    async def get(self, hold_id: HoldId) -> Hold | None: ...

    @abstractmethod
    async def save(self, hold: Hold, expected_version: int) -> None:
        """Lock optimista: persiste solo si la versión guardada es `expected_version` (si no, StaleVersion)."""

    @abstractmethod
    async def list_due(self, now: datetime, limit: int) -> list[Hold]:
        """Holds HELD con held_until < now."""


class OrderRepository(ABC):
    @abstractmethod
    async def add(self, order: Order) -> None: ...

    @abstractmethod
    async def get(self, order_id: OrderId) -> Order | None: ...

    @abstractmethod
    async def get_by_hold(self, hold_id: HoldId) -> Order | None: ...

    @abstractmethod
    async def save(self, order: Order, expected_version: int) -> None:
        """Lock optimista (StaleVersion)."""


class RefundRepository(ABC):
    @abstractmethod
    async def add(self, refund: Refund) -> bool:
        """Inserta; devuelve False si ya existía el `refund_id` (ON CONFLICT DO NOTHING)."""

    @abstractmethod
    async def get(self, refund_id: uuid.UUID) -> Refund | None: ...


# --------------------------------------------------------------------------- idempotencia (D6)
@dataclass(frozen=True)
class IdempotencyRequest:
    user_id: str
    method: str
    route: str
    key: str
    request_hash: str


class IdempotencyOutcome(StrEnum):
    STARTED = "STARTED"  # primera vez (o clave vencida): procesar
    REPLAY = "REPLAY"  # COMPLETED con el mismo hash: devolver la respuesta almacenada
    IN_PROGRESS = "IN_PROGRESS"  # en curso y vigente: 409 con Retry-After
    REUSED = "REUSED"  # mismo key, otro hash: 422


@dataclass(frozen=True)
class IdempotencyDecision:
    outcome: IdempotencyOutcome
    response_status: int | None = None
    response_body: dict | None = None
    retry_after: int | None = None


class IdempotencyStore(ABC):
    @abstractmethod
    async def begin(self, request: IdempotencyRequest, now: datetime) -> IdempotencyDecision:
        """Reserva la clave (IN_PROGRESS, 30 s) o informa qué hacer. Las claves de más de 24 h se tratan como nuevas."""

    @abstractmethod
    async def complete(
        self, request: IdempotencyRequest, response_status: int, response_body: dict, now: datetime
    ) -> None:
        """Guarda la respuesta; se ejecuta en la transacción del efecto de negocio."""

    @abstractmethod
    async def release(self, request: IdempotencyRequest) -> None:
        """Borra la fila: la clave no se consume (503 y 5xx)."""

    @abstractmethod
    async def purge_expired(self, now: datetime) -> int:
        """Borra las claves de más de 24 h (retención de D6) y devuelve cuántas borró."""


# --------------------------------------------------------------------------- Payments (D7, D8)
class PaymentsClient(ABC):
    """Cliente de Payments (el Circuit Breaker lo decora)."""

    @abstractmethod
    async def ensure_available(self) -> None:
        """Consulta el breaker ANTES de persistir. Lanza PaymentsUnavailable(retry_after) si está abierto."""

    @abstractmethod
    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        """POST /payments con Idempotency-Key = order_id. Devuelve {"payment_id", "status"}.
        Lanza PaymentsCallFailed ante timeout, error de conexión o 5xx."""


# --------------------------------------------------------------------------- eventos confiables (D9)
@dataclass(frozen=True)
class OutboxMessage:
    """Evento pendiente de publicar, con el envelope de D9."""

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
        """Registra el evento en la misma transacción que el cambio de estado. El nombre debe ser
        <contexto>.<entidad>.<hecho>.v<N> (ValueError si no)."""

    @abstractmethod
    async def claim_pending(self, limit: int) -> list[OutboxMessage]:
        """Eventos sin publicar, en orden de creación, bloqueados para esta transacción (FOR UPDATE SKIP LOCKED):
        dos relays en paralelo nunca reciben el mismo evento."""

    @abstractmethod
    async def mark_published(self, message_id: str, now: datetime) -> None: ...

    @abstractmethod
    async def record_failure(self, message_id: str, error: str) -> None:
        """Suma un intento y guarda el error; el evento sigue pendiente."""


class EventPublisher(ABC):
    @abstractmethod
    async def publish(self, message: OutboxMessage) -> None:
        """Publica con confirmación del broker (publisher confirms). Lanza si no hay confirmación."""


class InboxGuard(ABC):
    @abstractmethod
    async def first_time(self, message_id: str, consumer: str) -> bool:
        """True la primera vez que se ve (message_id, consumer); False en una redelivery."""


# --------------------------------------------------------------------------- unidad de trabajo
class UnitOfWork(ABC):
    """Transacción corta. Expone los repositorios y el Outbox ligados a ella."""

    holds: HoldRepository
    orders: OrderRepository
    refunds: RefundRepository
    outbox: Outbox
    inbox: InboxGuard
    idempotency: IdempotencyStore
    inventory: Sequence[InventoryStrategy]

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

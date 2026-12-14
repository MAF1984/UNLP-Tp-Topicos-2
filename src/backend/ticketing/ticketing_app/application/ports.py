import logging
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from ticketing_app.domain.models import ComponentStatus
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.refund import Refund, RefundAuditEntry, RefundStatus
from ticketing_app.domain.ticket import Ticket

logger = logging.getLogger("ticketing.uow")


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


class TokenVerifierPort(ABC):
    """Puerto de autenticación (D2, ADR 010 rev. 3): valida localmente el JWT de Identity y devuelve la identidad."""

    @abstractmethod
    async def verify(self, token: str) -> Identity:
        """Identidad del token. Lanza Unauthenticated si es inválido y AuthUnavailable si no se puede validar."""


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
    async def release_sold(self, hold: Hold) -> None:
        """Reembolso confirmado (ADR 008 rev. 2): SOLD -> RELEASED en seat_allocation y zone_hold,
        restituyendo el cupo disponible en zone_inventory."""

    @abstractmethod
    async def reacquire(self, hold: Hold, now: datetime) -> None:
        """Pago tardío (D10): readquiere como SOLD el inventario de un hold EXPIRED. Todo o nada: lanza SeatUnavailable
        o ZoneSoldOut si otro cliente ya lo tomó (el llamador lo ejecuta dentro de un `savepoint`)."""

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

    @abstractmethod
    async def expire_due(self, now: datetime, limit: int) -> list[HoldId]:
        """Expira, en la transacción actual, los holds HELD vencidos (en lotes, FOR UPDATE SKIP LOCKED): hold y líneas
        EXPIRED, cupo de zona restituido y la orden PENDING_PAYMENT asociada EXPIRED con `ticketing.order.failed.v1` por
        Outbox. Es la MISMA expiración que ejecuta la reserva perezosa de D5. Devuelve los ids expirados."""


@dataclass(frozen=True)
class OrderSummary:
    """Fila del listado de órdenes propias (GET /orders): sin tickets; `event_id` sale del hold."""

    order_id: OrderId
    hold_id: uuid.UUID
    event_id: uuid.UUID
    status: OrderStatus
    total_minor: int
    currency: str
    created_at: datetime
    version: int


class OrderRepository(ABC):
    @abstractmethod
    async def add(self, order: Order) -> None: ...

    @abstractmethod
    async def list_by_user(
        self, user_id: UserId, status: OrderStatus | None, page: int, page_size: int
    ) -> tuple[list[OrderSummary], int]:
        """Órdenes del usuario, de la más reciente a la más antigua (desempate por order_id descendente), y el total
        que cumple el filtro."""

    @abstractmethod
    async def get(self, order_id: OrderId) -> Order | None: ...

    @abstractmethod
    async def get_by_hold(self, hold_id: HoldId) -> Order | None: ...

    @abstractmethod
    async def save(self, order: Order, expected_version: int) -> None:
        """Lock optimista (StaleVersion). Persiste estado, pago y motivo de fallo; NO pisa `payment_attempts` ni
        `next_payment_attempt_at` (los gestionan los métodos de planificación de abajo) y deja de planificar el
        reintento cuando la orden ya no está pendiente o ya tiene pago."""

    @abstractmethod
    async def claim_payment_retries(self, now: datetime, lease: timedelta, limit: int) -> list[Order]:
        """Reclama órdenes con reintento de pago vencido (PENDING_PAYMENT, sin payment_id, menos de 4 intentos, hold
        HELD y vigente): suma un intento y adelanta `next_payment_attempt_at` a `now + lease`
        (FOR UPDATE SKIP LOCKED)."""

    @abstractmethod
    async def defer_payment_retries(self, now: datetime, until: datetime) -> int:
        """Reprograma a `until` los reintentos vencidos sin consumir intento (breaker abierto). Devuelve cuántos."""

    @abstractmethod
    async def schedule_payment_retry(self, order_id: OrderId, at: datetime | None) -> None:
        """Fija (o borra) el próximo reintento de una orden pendiente y sin pago."""

    @abstractmethod
    async def release_payment_attempt(self, order_id: OrderId, until: datetime) -> None:
        """Devuelve el intento reclamado (el breaker se abrió antes de llamar) y reprograma a `until`."""

    @abstractmethod
    async def list_paid_by_event_batch(
        self, event_id: uuid.UUID, *, after_order_id: uuid.UUID | None, limit: int
    ) -> list[Order]:
        """Lote paginado por cursor de órdenes PAID del evento (cancelación masiva, ADR 008 rev. 2)."""


class TicketRepository(ABC):
    @abstractmethod
    async def add_many(self, tickets: list[Ticket]) -> None: ...

    @abstractmethod
    async def list_by_order(self, order_id: OrderId) -> list[Ticket]: ...

    @abstractmethod
    async def set_status_by_order(self, order_id: OrderId, status: str) -> None: ...


class RefundRepository(ABC):
    @abstractmethod
    async def add(self, refund: Refund) -> bool:
        """Inserta; devuelve False si ya existe `refund_id` o un refund activo para `order_id`."""

    @abstractmethod
    async def get(self, refund_id: uuid.UUID) -> Refund | None: ...

    @abstractmethod
    async def get_active_by_order(self, order_id: OrderId) -> Refund | None: ...

    @abstractmethod
    async def list_refunds(
        self,
        *,
        user_id: UserId | None,
        status: RefundStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Refund], int]: ...

    @abstractmethod
    async def save(self, refund: Refund, expected_version: int | None = None) -> None:
        """Persiste el refund; si `expected_version` no coincide, lanza StaleVersion."""

    @abstractmethod
    async def add_audit(self, entry: RefundAuditEntry) -> None: ...

    @abstractmethod
    async def list_audit(self, refund_id: uuid.UUID) -> list[RefundAuditEntry]: ...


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


# --------------------------------------------------------------------------- proyección de Catalog (design D6-D9)
class EventSaleStatus(StrEnum):
    ON_SALE = "ON_SALE"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class EventSale:
    event_id: uuid.UUID
    status: EventSaleStatus
    last_event_at: datetime
    requires_queue: bool = False  # el evento exige token de admisión de la sala de espera (ADR 003)
    starts_at: datetime | None = None  # proyectado para ventana de devoluciones (ADR 008 rev. 2)


@dataclass(frozen=True)
class ProjectedSeat:
    seat_id: uuid.UUID
    row: str
    number: int


@dataclass(frozen=True)
class ProjectedSection:
    """Sección de un evento publicado, ya traducida al vocabulario de Ticketing (capa anticorrupción).

    `seats` solo aplica a `NUMBERED`; `capacity` solo a `GENERAL` (la sección es una zona: zone_id = section_id)."""

    section_id: uuid.UUID
    type: str
    price_minor: int
    currency: str
    seats: tuple[ProjectedSeat, ...] = ()
    capacity: int | None = None


class AdmissionVerifier(ABC):
    """Valida localmente el token de admisión de la sala de espera (ADR 003), sin llamar al Waiting Room."""

    @abstractmethod
    async def verify(self, token: str | None, *, user_id: str, event_id: uuid.UUID) -> None:
        """Lanza `AdmissionRequired` si falta, venció o no corresponde al usuario y al evento, y
        `AdmissionUnavailable` si no hay claves para validarlo."""


class QueueFlagStatus(StrEnum):
    APPLIED = "APPLIED"
    STALE = "STALE"  # un cambio de `requires_queue` más nuevo (o igual) ya se aplicó
    NOT_PROJECTED = "NOT_PROJECTED"  # el evento todavía no tiene `event_sale` (llegó antes que la publicación)


class CapacityChangeStatus(StrEnum):
    APPLIED = "APPLIED"
    STALE = "STALE"  # un cambio de capacidad más nuevo (o igual) ya se aplicó
    NOT_PROJECTED = "NOT_PROJECTED"  # la zona todavía no existe


@dataclass(frozen=True)
class CapacityChange:
    status: CapacityChangeStatus
    capacity: int = 0  # capacidad resultante (puede superar la pedida si hay held + sold)
    available: int = 0


class CatalogProjection(ABC):
    """Proyección local de lo que Catalog publica: estado de venta del evento, secciones, asientos y zonas."""

    @abstractmethod
    async def get_event_sale(self, event_id: uuid.UUID) -> EventSale | None: ...

    @abstractmethod
    async def upsert_event_sale(
        self,
        event_id: uuid.UUID,
        status: EventSaleStatus,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> bool:
        """Crea o actualiza el estado de venta solo si `occurred_at` es más nuevo que el guardado (D7).
        Devuelve si se aplicó."""

    @abstractmethod
    async def set_requires_queue(
        self,
        event_id: uuid.UUID,
        requires_queue: bool,
        occurred_at: datetime,
        *,
        starts_at: datetime | None = None,
    ) -> QueueFlagStatus:
        """Actualiza `requires_queue` solo si `occurred_at` es más nuevo que el último cambio del flag. Su línea de
        tiempo es independiente de la del estado de venta (`last_event_at`), para que un `updated` no vuelva
        obsoleto a un `published` o `cancelled` que llegue después."""

    @abstractmethod
    async def project_sections(self, event_id: uuid.UUID, sections: Sequence[ProjectedSection]) -> None:
        """Materializa secciones, asientos y zonas. Idempotente (ON CONFLICT DO NOTHING)."""

    @abstractmethod
    async def change_zone_capacity(
        self, zone_id: uuid.UUID, new_capacity: int, occurred_at: datetime
    ) -> CapacityChange:
        """Fija la capacidad de la zona preservando `capacity = available + held + sold` (D8): si `new_capacity` es
        menor que `held + sold`, la capacidad queda en `held + sold` y `available` en 0."""


@dataclass(frozen=True)
class SectionAvailability:
    section_id: uuid.UUID
    type: str
    capacity: int
    available: int
    unavailable_seat_ids: tuple[uuid.UUID, ...] | None = None  # solo NUMBERED y solo con include=seats


@dataclass(frozen=True)
class EventAvailability:
    event_id: uuid.UUID
    status: EventSaleStatus
    sections: tuple[SectionAvailability, ...]


class AvailabilityReader(ABC):
    """Lectura informativa de la disponibilidad desde el esquema propio (design D10); el camino de compra no la usa."""

    @abstractmethod
    async def get_availability(
        self, event_id: uuid.UUID, now: datetime, include_seats: bool
    ) -> EventAvailability | None:
        """None si no hay `event_sale`. Un hold vencido que el job aún no expiró cuenta como disponible."""


# --------------------------------------------------------------------------- unidad de trabajo
class UnitOfWork(ABC):
    """Transacción corta. Expone los repositorios y el Outbox ligados a ella."""

    holds: HoldRepository
    orders: OrderRepository
    refunds: RefundRepository
    tickets: TicketRepository
    outbox: Outbox
    inbox: InboxGuard
    catalog: CatalogProjection
    idempotency: IdempotencyStore
    inventory: Sequence[InventoryStrategy]

    async def __aenter__(self) -> "UnitOfWork":
        return self

    @abstractmethod
    def savepoint(self) -> AbstractAsyncContextManager[None]:
        """Punto de guardado dentro de la transacción: si el bloque lanza, se revierte solo lo hecho en él."""

    @abstractmethod
    async def try_advisory_lock(self, key: int) -> bool:
        """Bloqueo consultivo de transacción (pg_try_advisory_xact_lock): True si esta instancia lo obtuvo."""

    def after_commit(self, action: Callable[[], Awaitable[None]]) -> None:
        """Registra una acción que corre solo si la transacción se confirma (p. ej. invalidar una caché: hacerlo antes
        dejaría que un lector repoblara el valor anterior con la transacción todavía abierta). Si una acción falla se
        registra: no deshace la transacción ni corta a las demás."""
        self.__dict__.setdefault("_after_commit_actions", []).append(action)

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            await self.commit()
            await self._run_after_commit()
        else:
            await self.rollback()
            self.__dict__.pop("_after_commit_actions", None)

    async def _run_after_commit(self) -> None:
        for action in self.__dict__.pop("_after_commit_actions", []):
            try:
                await action()
            except Exception:  # noqa: BLE001 - la transacción ya está confirmada: no se deshace por una acción posterior
                logger.warning("Falló una acción after_commit; la transacción ya estaba confirmada", exc_info=True)

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.errors import HoldAlreadyExtended, HoldExpired, InvalidTransition, LimitExceeded, StaleVersion
from app.domain.ids import HoldId, SeatId, UserId, ZoneId

HOLD_TTL = timedelta(minutes=10)
HOLD_EXTENSION = timedelta(minutes=3)
MAX_SEATS_PER_ORDER = 6
MAX_ZONE_QTY_PER_ORDER = 8


class HoldStatus(StrEnum):
    HELD = "HELD"
    SOLD = "SOLD"
    EXPIRED = "EXPIRED"
    RELEASED = "RELEASED"


@dataclass
class Hold:
    """Agregado que ve la API y lleva `version` (D4). El tiempo lo aporta quien llama, desde el puerto Clock."""

    hold_id: HoldId
    user_id: UserId
    event_id: uuid.UUID
    seat_ids: tuple[SeatId, ...]
    zones: tuple[tuple[ZoneId, int], ...]
    held_until: datetime
    status: HoldStatus = HoldStatus.HELD
    extension_count: int = 0
    version: int = 1

    @classmethod
    def create(
        cls,
        hold_id: HoldId,
        user_id: UserId,
        event_id: uuid.UUID,
        seat_ids: tuple[SeatId, ...],
        zones: tuple[tuple[ZoneId, int], ...],
        now: datetime,
        ttl: timedelta = HOLD_TTL,
        max_seats: int = MAX_SEATS_PER_ORDER,
        max_zone_qty: int = MAX_ZONE_QTY_PER_ORDER,
    ) -> "Hold":
        if not seat_ids and not zones:
            raise ValueError("El hold debe incluir al menos un asiento o una zona")
        if any(qty < 1 for _, qty in zones):
            raise ValueError("La cantidad de cada zona debe ser al menos 1")
        if len(seat_ids) > max_seats or sum(qty for _, qty in zones) > max_zone_qty:
            raise LimitExceeded(f"Máximo {max_seats} asientos y {max_zone_qty} entradas de zona por orden")
        return cls(hold_id, user_id, event_id, tuple(seat_ids), tuple(zones), held_until=now + ttl)

    def is_expired(self, now: datetime) -> bool:
        """Vencido cuando held_until < now (mismo criterio que la disponibilidad, D5)."""
        return self.held_until < now

    def _require_held(self, action: str) -> None:
        if self.status != HoldStatus.HELD:
            raise InvalidTransition(f"Hold {self.status}: no se puede {action}")

    def _bump(self, status: HoldStatus) -> None:
        self.status = status
        self.version += 1

    def extend(self, now: datetime) -> None:
        """+3 min, una sola vez (D5). Falla sin cambiar nada si está vencido o ya se extendió."""
        self._require_held("extender")
        if self.is_expired(now):
            raise HoldExpired()
        if self.extension_count >= 1:
            raise HoldAlreadyExtended()
        self.held_until += HOLD_EXTENSION
        self.extension_count += 1
        self.version += 1

    def release(self, expected_version: int) -> None:
        """Libera con lock optimista: la versión informada (If-Match) debe ser la vigente."""
        if expected_version != self.version:
            raise StaleVersion()
        self._require_held("liberar")
        self._bump(HoldStatus.RELEASED)

    def expire(self) -> None:
        """Lo aplica el job de expiración sobre holds ya vencidos."""
        self._require_held("expirar")
        self._bump(HoldStatus.EXPIRED)

    def mark_sold(self) -> None:
        """Pago confirmado: vale aun con held_until vencido si nadie tomó el inventario (D10)."""
        self._require_held("vender")
        self._bump(HoldStatus.SOLD)

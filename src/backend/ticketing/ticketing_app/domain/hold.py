import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ticketing_app.domain.errors import HoldAlreadyExtended, HoldExpired, InvalidTransition, LimitExceeded, StaleVersion
from ticketing_app.domain.ids import HoldId, SeatId, UserId, ZoneId
from ticketing_app.domain.money import Money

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
    unit_prices: dict[str, int]  # copia del precio unitario por asiento o zona, tomada al crear (D4)
    currency: str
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
        *,
        unit_prices: Mapping[str, int],
        currency: str,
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
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("currency debe ser un código de 3 letras mayúsculas (ISO 4217)")
        snapshot: dict[str, int] = {}
        for line_id in [*map(str, seat_ids), *(str(zone) for zone, _ in zones)]:
            price = unit_prices.get(line_id)
            if not isinstance(price, int) or isinstance(price, bool) or price < 0:
                raise ValueError(f"Falta un precio unitario válido para {line_id}")
            snapshot[line_id] = price
        return cls(
            hold_id, user_id, event_id, tuple(seat_ids), tuple(zones), held_until=now + ttl,
            unit_prices=snapshot, currency=currency,
        )

    def price(self) -> Money:
        """Total del hold calculado solo desde la copia del precio tomada al crearlo (nunca del catálogo vigente)."""
        lines = [*map(str, self.seat_ids), *(str(zone) for zone, _ in self.zones)]
        if not self.currency or any(line not in self.unit_prices for line in lines):
            raise ValueError("El hold no tiene la copia del precio de todas sus líneas")
        seats = sum(self.unit_prices[str(seat)] for seat in self.seat_ids)
        zones = sum(self.unit_prices[str(zone)] * qty for zone, qty in self.zones)
        return Money(seats + zones, self.currency)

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

    def reacquire(self) -> None:
        """Pago tardío (D10): un hold EXPIRED cuyo inventario se pudo readquirir pasa a SOLD."""
        if self.status != HoldStatus.EXPIRED:
            raise InvalidTransition(f"Hold {self.status}: solo un hold EXPIRED se readquiere")
        self._bump(HoldStatus.SOLD)

    def mark_sold(self) -> None:
        """Pago confirmado: vale aun con held_until vencido si nadie tomó el inventario (D10)."""
        self._require_held("vender")
        self._bump(HoldStatus.SOLD)

    def release_after_refund(self) -> None:
        """Reembolso confirmado (ADR 008 rev. 2): libera un hold SOLD para mantener el invariante de inventario."""
        if self.status != HoldStatus.SOLD:
            raise InvalidTransition(f"Hold {self.status}: solo un hold SOLD se libera tras reembolso")
        self._bump(HoldStatus.RELEASED)

"""Circuit Breaker hacia Payments (D8): implementación propia, sin dependencias, con el `Clock` inyectado.

CLOSED --(tasa de fallos >= 50 % en una ventana deslizante de 20 llamadas, mínimo 10)--> OPEN (30 s)
OPEN --(pasan 30 s)--> HALF_OPEN (3 llamadas de prueba)
HALF_OPEN --(las 3 tienen éxito)--> CLOSED     HALF_OPEN --(una falla)--> OPEN (otros 30 s)

Solo cuentan como fallo los timeouts, los errores de conexión y los 5xx (`PaymentsCallFailed`); un 2xx (incluido el
202 `UNKNOWN`) y un 4xx significan que Payments respondió, así que cuentan como éxito. Con el circuito abierto se
falla cerrado (`PaymentsUnavailable` con `retry_after`) sin llamar a Payments.
"""

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ticketing_app.application.ports import Clock, PaymentsClient
from ticketing_app.domain.errors import PaymentsCallFailed, PaymentsRejected, PaymentsUnavailable


class BreakerState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass(frozen=True)
class BreakerConfig:
    failure_rate_threshold: float = 0.5
    window_size: int = 20
    min_calls: int = 10
    open_seconds: float = 30.0
    half_open_permits: int = 3
    permit_ttl_seconds: float = 15.0  # una reserva de permiso que nunca se usa se devuelve pasado este tiempo

    def __post_init__(self):
        if not 0 < self.failure_rate_threshold <= 1:
            raise ValueError("failure_rate_threshold debe estar en (0, 1]")
        if self.window_size < 1 or self.min_calls < 1 or self.min_calls > self.window_size:
            raise ValueError("min_calls debe estar entre 1 y window_size")
        if self.open_seconds <= 0 or self.permit_ttl_seconds <= 0:
            raise ValueError("open_seconds y permit_ttl_seconds deben ser positivos")
        if self.half_open_permits < 1:
            raise ValueError("half_open_permits debe ser al menos 1")


class CircuitBreaker:
    """Máquina de estados del breaker. No es thread-safe: se usa desde un único event loop (asyncio)."""

    def __init__(self, config: BreakerConfig, clock: Clock):
        self.config = config
        self._clock = clock
        self._state = BreakerState.CLOSED
        self._window: deque[bool] = deque(maxlen=config.window_size)  # True = éxito
        self._opened_at: datetime | None = None
        self._reset_half_open()

    # ------------------------------------------------------------------ estado
    @property
    def state(self) -> BreakerState:
        self._refresh()
        return self._state

    def _reset_half_open(self) -> None:
        self._reservations: list[datetime] = []  # permisos reservados por una consulta previa y todavía sin usar
        self._in_flight = 0
        self._granted = 0
        self._successes = 0

    def _refresh(self) -> None:
        if self._state == BreakerState.OPEN and self._clock.now() - self._opened_at >= timedelta(
            seconds=self.config.open_seconds
        ):
            self._state = BreakerState.HALF_OPEN
            self._reset_half_open()

    def _open(self) -> None:
        self._state = BreakerState.OPEN
        self._opened_at = self._clock.now()
        self._reset_half_open()

    def _retry_after_open(self) -> int:
        remaining = timedelta(seconds=self.config.open_seconds) - (self._clock.now() - self._opened_at)
        return max(1, math.ceil(remaining.total_seconds()))

    # ------------------------------------------------------------------ permisos de prueba
    def _expire_reservations(self) -> None:
        ttl = timedelta(seconds=self.config.permit_ttl_seconds)
        now = self._clock.now()
        alive = [r for r in self._reservations if now - r < ttl]
        self._granted -= len(self._reservations) - len(alive)  # las reservas vencidas devuelven su permiso
        self._reservations = alive

    def _acquire_permit(self) -> None:
        self._expire_reservations()
        if self._granted >= self.config.half_open_permits:
            raise PaymentsUnavailable(retry_after=1)
        self._granted += 1

    # ------------------------------------------------------------------ API usada por el decorador
    def check(self) -> None:
        """Consulta previa (antes de persistir): CLOSED no reserva nada; HALF_OPEN reserva un permiso de prueba."""
        state = self.state
        if state == BreakerState.OPEN:
            raise PaymentsUnavailable(retry_after=self._retry_after_open())
        if state == BreakerState.HALF_OPEN:
            self._acquire_permit()
            self._reservations.append(self._clock.now())

    def begin_call(self) -> None:
        """Antes de la llamada real: usa el permiso reservado por `check` o, sin reserva, intenta tomar uno."""
        state = self.state
        if state == BreakerState.OPEN:
            raise PaymentsUnavailable(retry_after=self._retry_after_open())
        if state == BreakerState.HALF_OPEN:
            self._expire_reservations()
            if self._reservations:
                self._reservations.pop(0)
            else:
                self._acquire_permit()
            self._in_flight += 1

    def abandon(self) -> None:
        """La llamada terminó sin resultado atribuible a Payments (p. ej. un bug): se devuelve el permiso."""
        if self._state == BreakerState.HALF_OPEN and self._in_flight > 0:
            self._in_flight -= 1
            self._granted -= 1

    def record(self, success: bool) -> None:
        """Registra el resultado de una llamada que ya empezó (`begin_call`)."""
        state = self.state
        if state == BreakerState.CLOSED:
            self._window.append(success)
            failures = self._window.count(False)
            if (
                len(self._window) >= self.config.min_calls
                and failures / len(self._window) >= self.config.failure_rate_threshold
            ):
                self._open()
        elif state == BreakerState.HALF_OPEN and self._in_flight > 0:
            self._in_flight -= 1
            if not success:
                self._open()
            else:
                self._successes += 1
                if self._successes >= self.config.half_open_permits:
                    self._state = BreakerState.CLOSED
                    self._window.clear()
                    self._reset_half_open()
        # En OPEN el resultado de una llamada que empezó antes de abrir se ignora.


class CircuitBreakerPaymentsClient(PaymentsClient):
    """Decorador de `PaymentsClient` con el breaker (D8). Cumple la misma interfaz que el cliente que envuelve."""

    def __init__(self, inner: PaymentsClient, breaker: CircuitBreaker):
        self.inner = inner
        self.breaker = breaker

    async def ensure_available(self) -> None:
        self.breaker.check()

    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        self.breaker.begin_call()  # falla cerrado si el circuito está abierto, sin llamar a Payments
        try:
            result = await self.inner.create_payment(order_id=order_id, amount_minor=amount_minor, currency=currency)
        except PaymentsCallFailed:
            self.breaker.record(False)
            raise
        except PaymentsRejected:
            self.breaker.record(True)  # Payments respondió (4xx): está sano
            raise
        except Exception:
            self.breaker.abandon()
            raise
        self.breaker.record(True)
        return result

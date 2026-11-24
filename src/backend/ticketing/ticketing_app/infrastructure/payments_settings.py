import os
from dataclasses import dataclass, field

from ticketing_app.infrastructure.adapters.circuit_breaker import BreakerConfig


@dataclass(frozen=True)
class PaymentsClientSettings:
    """Cliente de Payments y Circuit Breaker (D8) por variables de entorno; los valores por defecto son los de D8."""

    base_url: str = "http://payments:8000"
    call_timeout_s: float = 6.0
    max_connections: int = 50
    breaker: BreakerConfig = field(default_factory=BreakerConfig)

    def __post_init__(self):
        if self.call_timeout_s <= 0 or self.max_connections < 1:
            raise ValueError("PAYMENTS_CALL_TIMEOUT_S y PAYMENTS_MAX_CONNECTIONS deben ser positivos")

    @classmethod
    def from_env(cls) -> "PaymentsClientSettings":
        defaults = BreakerConfig()
        return cls(
            base_url=os.getenv("PAYMENTS_BASE_URL", cls.base_url),
            call_timeout_s=float(os.getenv("PAYMENTS_CALL_TIMEOUT_S", cls.call_timeout_s)),
            max_connections=int(os.getenv("PAYMENTS_MAX_CONNECTIONS", cls.max_connections)),
            breaker=BreakerConfig(
                failure_rate_threshold=float(os.getenv("BREAKER_FAILURE_RATE", defaults.failure_rate_threshold)),
                window_size=int(os.getenv("BREAKER_WINDOW_SIZE", defaults.window_size)),
                min_calls=int(os.getenv("BREAKER_MIN_CALLS", defaults.min_calls)),
                open_seconds=float(os.getenv("BREAKER_OPEN_SECONDS", defaults.open_seconds)),
                half_open_permits=int(os.getenv("BREAKER_HALF_OPEN_PERMITS", defaults.half_open_permits)),
                permit_ttl_seconds=float(os.getenv("BREAKER_PERMIT_TTL_S", defaults.permit_ttl_seconds)),
            ),
        )

import random
from dataclasses import dataclass

MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class RetryPolicy:
    """Reintento con backoff exponencial y jitter (ADR 009): base * factor^(intento-1) con ±jitter; máx. 5 intentos."""

    base_delay_s: float = 1.0
    factor: float = 2.0
    jitter: float = 0.25
    max_attempts: int = MAX_ATTEMPTS

    def delay_s(self, attempt: int, rng: random.Random | None = None) -> float:
        """Espera antes del reintento que sigue a la falla número `attempt` (1, 2, ...)."""
        nominal = self.base_delay_s * self.factor ** (attempt - 1)
        return nominal * (1 + (rng or random).uniform(-self.jitter, self.jitter))

    def should_dead_letter(self, attempt: int) -> bool:
        """Tras la falla número `max_attempts` el mensaje va a la DLQ."""
        return attempt >= self.max_attempts

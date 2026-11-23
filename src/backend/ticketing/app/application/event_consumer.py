import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.application.ports import UnitOfWork
from app.domain.errors import StaleVersion

MAX_ATTEMPTS = 5

Handler = Callable[[UnitOfWork, dict], Awaitable[None]]


@dataclass(frozen=True)
class RetryPolicy:
    """Reintento con backoff exponencial y jitter (D9): base * factor^(intento-1) con ±jitter; máximo 5 intentos."""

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


async def process_event(
    uow_factory: Callable[[], UnitOfWork], envelope: dict, consumer: str, handler: Handler
) -> bool:
    """Procesa un evento de forma idempotente: el inbox y el efecto comparten transacción.

    True si procesó el evento; False si ya lo había visto (duplicado, sin efecto). Si el handler falla, el rollback
    deshace también la fila del inbox, de modo que la reentrega vuelve a intentarlo.
    """
    async with uow_factory() as uow:
        if not await uow.inbox.first_time(envelope["message_id"], consumer):
            return False
        await handler(uow, envelope)
    return True


async def process_event_retrying(
    uow_factory: Callable[[], UnitOfWork], envelope: dict, consumer: str, handler: Handler, attempts: int = 3
) -> bool:
    """`process_event` que, ante un `StaleVersion` (otra transacción cambió el agregado entre la lectura y el guardado,
    p. ej. la expiración), vuelve a leer y reintenta en una transacción nueva: gana una y la otra relee (D5, D10)."""
    for attempt in range(1, attempts + 1):
        try:
            return await process_event(uow_factory, envelope, consumer, handler)
        except StaleVersion:
            if attempt == attempts:
                raise
    raise AssertionError("inalcanzable")

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class WaitingRoomSettings:
    """Valores por defecto del ADR 003 (supuestos del TP, ajustables con `WR_*`)."""

    admit_per_second: int = 10  # N: admisiones por ciclo (1 s) y por evento
    cycle_ms: int = 900  # ventana mínima entre ciclos de un mismo evento (entre todas las instancias)
    max_active: int = 100  # K: compradores activos en checkout por evento
    token_ttl_s: int = 600  # vida del token de admisión
    presence_timeout_s: int = 60  # sin heartbeat durante este tiempo se libera la posición
    min_poll_interval_ms: int = 1000  # una consulta de posición por segundo y por usuario
    poll_min_ms: int = 2000
    poll_max_ms: int = 10000
    poll_step_ms: int = 10  # cuánto crece la espera sugerida por cada persona delante
    jitter: float = 0.2  # ±20 % para no sincronizar las consultas


def suggested_poll_ms(position: int, settings: WaitingRoomSettings, rng: Callable[[], float]) -> int:
    """Espera sugerida antes de la próxima consulta: crece con la posición, tiene tope y lleva jitter."""
    base = min(settings.poll_max_ms, settings.poll_min_ms + (position - 1) * settings.poll_step_ms)
    factor = 1 + (rng() * 2 - 1) * settings.jitter
    return round(base * factor)

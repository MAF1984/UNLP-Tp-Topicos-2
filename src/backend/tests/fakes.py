"""Fakes de puertos compartidos por los tests de Ticketing y Payments."""

from datetime import UTC, datetime, timedelta

from app.application.ports import Clock


class FakeClock(Clock):
    """Reloj controlable: permite avanzar el tiempo sin dormir (TTL de holds, retención de claves)."""

    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> datetime:
        """Avanza el reloj (ej. advance(minutes=10))."""
        self._now += timedelta(**kwargs)
        return self._now

    def set(self, instant: datetime) -> None:
        self._now = instant

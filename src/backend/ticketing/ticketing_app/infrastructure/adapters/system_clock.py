from datetime import UTC, datetime

from ticketing_app.application.ports import Clock


class SystemClock(Clock):
    """Reloj real (UTC) para el runtime."""

    def now(self) -> datetime:
        return datetime.now(UTC)

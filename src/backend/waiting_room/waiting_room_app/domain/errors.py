class WaitingRoomError(Exception):
    """Error de negocio del Waiting Room; `code` es el valor estable de `error.code` en la API."""

    code = "WAITING_ROOM_ERROR"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class Unauthenticated(WaitingRoomError):
    code = "UNAUTHENTICATED"


class ForbiddenRole(WaitingRoomError):
    code = "FORBIDDEN_ROLE"


class AuthUnavailable(WaitingRoomError):
    code = "AUTH_UNAVAILABLE"


class EventNotFound(WaitingRoomError):
    code = "EVENT_NOT_FOUND"


class QueueNotRequired(WaitingRoomError):
    code = "QUEUE_NOT_REQUIRED"


class NotInQueue(WaitingRoomError):
    code = "NOT_IN_QUEUE"


class TooManyRequests(WaitingRoomError):
    code = "TOO_MANY_REQUESTS"

    def __init__(self, retry_after_ms: int) -> None:
        super().__init__("Consultaste tu posición demasiado seguido.")
        self.retry_after_ms = retry_after_ms


class QueueUnavailable(WaitingRoomError):
    """`redis-queue` no responde: los eventos con cola pausan la venta (fail closed, ADR 003)."""

    code = "QUEUE_UNAVAILABLE"

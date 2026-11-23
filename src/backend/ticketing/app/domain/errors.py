class DomainError(Exception):
    """Error de dominio con un código estable del contrato (D13). No conoce HTTP."""

    code = "DOMAIN_ERROR"
    default_message = "Error de dominio"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


class SeatUnavailable(DomainError):
    code = "SEAT_UNAVAILABLE"
    default_message = "El asiento no está disponible"


class ZoneSoldOut(DomainError):
    code = "ZONE_SOLD_OUT"
    default_message = "No quedan entradas suficientes en la zona"


class StaleVersion(DomainError):
    code = "STALE_VERSION"
    default_message = "La versión informada no coincide con la vigente"


class LimitExceeded(DomainError):
    code = "LIMIT_EXCEEDED"
    default_message = "Se superó el límite de la orden"


class HoldExpired(DomainError):
    code = "HOLD_EXPIRED"
    default_message = "El hold venció"


class HoldAlreadyExtended(DomainError):
    code = "HOLD_ALREADY_EXTENDED"
    default_message = "El hold ya fue extendido una vez"


class InvalidTransition(DomainError):
    code = "INVALID_TRANSITION"
    default_message = "Transición de estado no permitida"


class UnhandledPaymentState(DomainError):
    code = "UNHANDLED_PAYMENT_STATE"
    default_message = "Combinación orden/hold no prevista para un pago exitoso"


class HoldNotFound(DomainError):
    code = "HOLD_NOT_FOUND"
    default_message = "El hold no existe o no pertenece al usuario"


class OrderNotFound(DomainError):
    code = "ORDER_NOT_FOUND"
    default_message = "La orden no existe o no pertenece al usuario"


class SeatNotFound(DomainError):
    code = "SEAT_NOT_FOUND"
    default_message = "El asiento no existe en el evento"


class PaymentsUnavailable(DomainError):
    """Circuit Breaker abierto: fail closed (D8). `retry_after` en segundos para el header Retry-After."""

    code = "PAYMENTS_UNAVAILABLE"
    default_message = "El servicio de pagos no está disponible"

    def __init__(self, retry_after: int = 1, message: str | None = None):
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


class PaymentsCallFailed(DomainError):
    """La llamada a Payments falló (timeout, conexión o 5xx) después de persistir la orden (D7)."""

    code = "PAYMENTS_CALL_FAILED"
    default_message = "Falló la llamada a Payments"


class ZoneNotFound(DomainError):
    code = "ZONE_NOT_FOUND"
    default_message = "La zona no existe en el evento"


class Unauthenticated(DomainError):
    code = "UNAUTHENTICATED"
    default_message = "Falta o es inválida la identidad del request"


class Forbidden(DomainError):
    code = "FORBIDDEN"
    default_message = "El rol no puede realizar esta operación"


class InvalidRequest(DomainError):
    code = "VALIDATION_ERROR"
    default_message = "El request es inválido"


class IfMatchRequired(DomainError):
    code = "IF_MATCH_REQUIRED"
    default_message = "Falta el header If-Match con la versión del hold"

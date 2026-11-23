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

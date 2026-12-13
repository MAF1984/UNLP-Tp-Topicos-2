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
    default_message = "Falta o es inválido el token de acceso"


class Forbidden(DomainError):
    code = "FORBIDDEN"
    default_message = "El rol no puede realizar esta operación"


class InvalidRequest(DomainError):
    code = "VALIDATION_ERROR"
    default_message = "El request es inválido"


class IfMatchRequired(DomainError):
    code = "IF_MATCH_REQUIRED"
    default_message = "Falta el header If-Match con la versión del hold"


class IdempotencyKeyRequired(DomainError):
    code = "IDEMPOTENCY_KEY_REQUIRED"
    default_message = "Falta el header Idempotency-Key o no es un UUID válido"


class IdempotencyKeyReused(DomainError):
    code = "IDEMPOTENCY_KEY_REUSED"
    default_message = "La Idempotency-Key ya se usó con otro payload"


class IdempotencyInProgress(DomainError):
    """Hay una solicitud con la misma clave todavía en curso: 409 con Retry-After."""

    code = "IDEMPOTENCY_IN_PROGRESS"
    default_message = "Hay una solicitud con esta Idempotency-Key en curso"

    def __init__(self, retry_after: int = 1, message: str | None = None):
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


class PaymentsRejected(DomainError):
    """Payments respondió 4xx: el servicio está sano, la solicitud fue rechazada (no cuenta como fallo del breaker)."""

    code = "PAYMENTS_REJECTED"
    default_message = "Payments rechazó la solicitud"

    def __init__(self, status: int = 422, upstream_code: str | None = None, message: str | None = None):
        super().__init__(message)
        self.status = status
        self.upstream_code = upstream_code


class HoldHasOrder(DomainError):
    """El hold ya tiene una orden: liberarlo dejaría un pago en curso sin inventario (se cobraría sin entregar)."""

    code = "HOLD_HAS_ORDER"
    default_message = "El hold ya tiene una orden asociada y no se puede liberar"


class AuthUnavailable(DomainError):
    """No se pudo obtener el JWKS de Identity y no hay claves en caché: no se puede validar (503, no 401)."""

    code = "IDENTITY_UNAVAILABLE"
    default_message = "No se pudo validar el token porque Identity no está disponible"


class AdmissionRequired(DomainError):
    """El evento exige sala de espera y falta un token de admisión válido para este usuario y evento (403)."""

    code = "ADMISSION_REQUIRED"
    default_message = "Este evento requiere pasar por la sala de espera: falta un token de admisión válido"


class AdmissionUnavailable(DomainError):
    """Sin claves del Waiting Room para validar el token y sin poder obtenerlas: fail closed (solo eventos con cola)."""

    code = "ADMISSION_UNAVAILABLE"
    default_message = "No se pudo validar la admisión porque la sala de espera no está disponible"


class EventNotProjected(DomainError):
    """Un `updated` de Catalog llegó antes que la publicación del evento. Es transitoria: el consumidor la reintenta."""

    code = "EVENT_NOT_PROJECTED"
    default_message = "El evento todavía no se proyectó"


class SectionNotProjected(DomainError):
    """Un evento de Catalog se refiere a una sección que todavía no se proyectó (llegó antes que la publicación).
    Es transitoria: el consumidor la reintenta con backoff."""

    code = "SECTION_NOT_PROJECTED"
    default_message = "La sección todavía no está proyectada"


class EventNotOnSale(DomainError):
    code = "EVENT_NOT_ON_SALE"
    default_message = "El evento fue cancelado y ya no admite ventas"


class EventNotFound(DomainError):
    code = "EVENT_NOT_FOUND"
    default_message = "El evento no existe en Ticketing"


class RefundNotFound(DomainError):
    code = "REFUND_NOT_FOUND"
    default_message = "La devolución no existe o no pertenece al usuario"


class RefundAlreadyActive(DomainError):
    code = "REFUND_ALREADY_ACTIVE"
    default_message = "La orden ya tiene una solicitud de devolución activa"


class RefundWindowClosed(DomainError):
    code = "REFUND_WINDOW_CLOSED"
    default_message = "Se superó el plazo límite previo al evento para solicitar devolución"


class RefundInvalidState(DomainError):
    code = "REFUND_INVALID_STATE"
    default_message = "El estado actual de la devolución no admite esta operación"


class OrderNotPaid(DomainError):
    code = "ORDER_NOT_PAID"
    default_message = "Solo se puede solicitar devolución sobre órdenes en estado PAID"

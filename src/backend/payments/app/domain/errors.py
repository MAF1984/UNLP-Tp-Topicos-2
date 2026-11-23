class DomainError(Exception):
    """Error de dominio con un código estable del contrato (D13). No conoce HTTP."""

    code = "DOMAIN_ERROR"
    default_message = "Error de dominio"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


class InvalidTransition(DomainError):
    code = "INVALID_TRANSITION"
    default_message = "Transición de estado no permitida"


class StaleVersion(DomainError):
    code = "STALE_VERSION"
    default_message = "La versión informada no coincide con la vigente"


class PaymentNotFound(DomainError):
    code = "PAYMENT_NOT_FOUND"
    default_message = "El pago no existe"


class IdempotencyKeyRequired(DomainError):
    code = "IDEMPOTENCY_KEY_REQUIRED"
    default_message = "Falta el header Idempotency-Key o no es un UUID válido"


class IdempotencyKeyReused(DomainError):
    code = "IDEMPOTENCY_KEY_REUSED"
    default_message = "La Idempotency-Key ya se usó con otro payload"


class InvalidSignature(DomainError):
    code = "INVALID_SIGNATURE"
    default_message = "Firma o marca de tiempo inválida"


class InvalidRequest(DomainError):
    code = "VALIDATION_ERROR"
    default_message = "El request es inválido"

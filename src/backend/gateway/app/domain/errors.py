class DomainError(Exception):
    """Error del Gateway con un código estable del contrato (envelope {code, message, request_id})."""

    code = "GATEWAY_ERROR"
    status = 500
    default_message = "Error del Gateway"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


class Unauthenticated(DomainError):
    code, status, default_message = "UNAUTHENTICATED", 401, "Falta o es inválida la credencial"


class Forbidden(DomainError):
    code, status, default_message = "FORBIDDEN", 403, "El rol no puede realizar esta operación"


class UpstreamUnavailable(DomainError):
    code, status, default_message = "UPSTREAM_UNAVAILABLE", 503, "El servicio de destino no está disponible"


class UpstreamTimeout(DomainError):
    code, status, default_message = "UPSTREAM_TIMEOUT", 504, "El servicio de destino no respondió a tiempo"

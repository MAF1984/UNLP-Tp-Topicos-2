class CatalogError(Exception):
    """Excepción base del dominio de Catalog (independiente de HTTP)."""

    code: str = "CATALOG_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(CatalogError):
    code = "VALIDATION_ERROR"


class UnauthenticatedError(CatalogError):
    code = "UNAUTHENTICATED"


class AuthUnavailableError(CatalogError):
    code = "AUTH_UNAVAILABLE"


class ForbiddenRoleError(CatalogError):
    code = "FORBIDDEN_ROLE"


class ForbiddenOwnershipError(CatalogError):
    code = "FORBIDDEN_OWNERSHIP"


class EventNotFoundError(CatalogError):
    code = "EVENT_NOT_FOUND"


class SectionNotFoundError(CatalogError):
    code = "SECTION_NOT_FOUND"


class EventNotPublishableError(CatalogError):
    code = "EVENT_NOT_PUBLISHABLE"


class InvalidStateTransitionError(CatalogError):
    code = "INVALID_STATE_TRANSITION"


class EventPublishedImmutableFieldsError(CatalogError):
    code = "EVENT_PUBLISHED_IMMUTABLE_FIELDS"


class EventCancelledError(CatalogError):
    code = "EVENT_CANCELLED"


class SectionAlreadyExistsError(CatalogError):
    code = "SECTION_ALREADY_EXISTS"


class DuplicateSeatError(CatalogError):
    code = "DUPLICATE_SEAT"


class SeatLimitExceededError(CatalogError):
    code = "SEAT_LIMIT_EXCEEDED"


class SectionNotNumberedError(CatalogError):
    code = "SECTION_NOT_NUMBERED"


class LayoutImmutableError(CatalogError):
    code = "LAYOUT_IMMUTABLE"

"""Errores del backend normalizados: un único formato para los de Identity, Catalog, Ticketing y el Gateway."""

import json
from collections.abc import Mapping

import httpx

GENERIC_MESSAGE = "No pudimos completar la operación."
_SESSION_INVALID_MESSAGE = "Tu sesión no es válida o expiró. Iniciá sesión de nuevo."

# Mensajes en español para los códigos de negocio conocidos (design, decisión 5).
MESSAGES: dict[str, str] = {
    "UNAUTHENTICATED": _SESSION_INVALID_MESSAGE,
    "FORBIDDEN": "No tenés permiso para realizar esta acción.",
    "INVALID_CREDENTIALS": "El email o la contraseña no son correctos.",
    "EMAIL_ALREADY_EXISTS": "Ese email ya está registrado.",
    "FORBIDDEN_ROLE": "Tu tipo de cuenta no permite esta acción.",
    "FORBIDDEN_OWNERSHIP": "Ese evento pertenece a otra persona.",
    "EVENT_NOT_FOUND": "No encontramos ese evento.",
    "SECTION_NOT_FOUND": "No encontramos esa sección.",
    "EVENT_NOT_PUBLISHABLE": "No se puede publicar todavía: necesita al menos una sección y una fecha futura.",
    "INVALID_STATE_TRANSITION": "El evento ya está publicado o cancelado: no se puede hacer ese cambio.",
    "EVENT_PUBLISHED_IMMUTABLE_FIELDS": "El evento ya publicado no permite cambiar ese dato.",
    "LAYOUT_IMMUTABLE": "El evento ya publicado no permite cambiar la distribución de sus asientos.",
    "EVENT_CANCELLED": "El evento está cancelado.",
    "SEAT_LIMIT_EXCEEDED": "Una sección admite hasta 5000 asientos.",
    "DUPLICATE_SEAT": "Hay asientos repetidos en las filas indicadas.",
    "ACCOUNT_LOCKED": "Tu cuenta está bloqueada temporalmente por demasiados intentos fallidos.",
    "INVALID_REFRESH_TOKEN": _SESSION_INVALID_MESSAGE,
    "REFRESH_TOKEN_REUSED": _SESSION_INVALID_MESSAGE,
    "VALIDATION_ERROR": "Revisá los datos ingresados.",
    "SEAT_UNAVAILABLE": "Alguno de los asientos elegidos ya no está disponible. Volvé a elegir otros asientos.",
    "ZONE_SOLD_OUT": "La zona elegida se agotó.",
    "SEAT_NOT_FOUND": "La venta de este evento todavía no está habilitada en la demo.",
    "ZONE_NOT_FOUND": "La venta de este evento todavía no está habilitada en la demo.",
    "LIMIT_EXCEEDED": "Superaste el máximo de entradas permitido por orden.",
    "HOLD_EXPIRED": "Tu reserva venció. Volvé al evento para elegir de nuevo.",
    "HOLD_NOT_FOUND": "No encontramos esa reserva. Puede haber vencido.",
    "STALE_VERSION": "La reserva cambió mientras la mirabas. Volvé al evento.",
    "HOLD_HAS_ORDER": "Esa reserva ya tiene una orden en curso y no se puede liberar.",
    "IDEMPOTENCY_IN_PROGRESS": "La operación sigue en proceso. Esperá unos segundos y volvé a intentar.",
    "IDEMPOTENCY_KEY_REUSED": "Esta operación ya se envió con otros datos. Volvé a empezar.",
    "PAYMENTS_UNAVAILABLE": "No podemos aceptar compras en este momento. Volvé a intentar en unos segundos.",
    "REFUND_NOT_FOUND": "No encontramos esa devolución.",
    "REFUND_ALREADY_ACTIVE": "Ya existe una solicitud de devolución activa para esta compra.",
    "REFUND_WINDOW_CLOSED": (
        "Ya venció el plazo para solicitar la devolución (se requiere al menos 48 h antes del evento)."
    ),
    "REFUND_INVALID_STATE": "Esta devolución ya fue procesada.",
    "ORDER_NOT_PAID": "Solo se pueden devolver compras pagadas.",
    "USER_NOT_FOUND": "No encontramos ningún usuario con ese identificador.",
    "LAST_ADMIN_PROTECTED": "No se puede quitar el rol ni deshabilitar al último administrador activo.",
    "ADMISSION_REQUIRED": "Este evento requiere pasar por la sala de espera antes de elegir tus entradas.",
    "QUEUE_UNAVAILABLE": "La sala de espera no está disponible en este momento. Probá de nuevo en unos instantes.",
    "NOT_IN_QUEUE": "Tu lugar en la sala de espera venció o saliste de la cola. Volvé a ingresar.",
    "QUEUE_NOT_REQUIRED": "Este evento no requiere sala de espera. Podés comprar directamente.",
    "TOO_MANY_REQUESTS": "Demasiadas consultas seguidas. Esperá un instante antes de volver a intentar.",
    "SECTION_ALREADY_EXISTS": "Ya existe una sección con ese nombre en el evento.",
    "UPSTREAM_UNAVAILABLE": "El servicio no está disponible en este momento. Probá de nuevo en unos instantes.",
    "UPSTREAM_TIMEOUT": "El servicio tardó demasiado en responder. Probá de nuevo.",
    "UNEXPECTED_RESPONSE": "Recibimos una respuesta inesperada del servidor.",
}


class ApiError(Exception):
    """Error devuelto por el Gateway (o de transporte), ya normalizado."""

    def __init__(self, status: int, code: str, message: str, request_id: str, retry_after: int | None = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.retry_after = retry_after


def _parse_retry_after(headers: Mapping[str, str]) -> int | None:
    value = (headers.get("Retry-After") or "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else None


def _load_json(body: bytes | str | None) -> object:
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None


def normalize_error(status: int, headers: Mapping[str, str], body: bytes | str | None, request_id: str) -> ApiError:
    """Convierte cualquier respuesta de error en un `ApiError`; nunca falla ante un cuerpo inesperado."""
    retry_after = _parse_retry_after(headers)
    payload = _load_json(body)

    if isinstance(payload, dict):
        nested = payload.get("error")
        if isinstance(nested, dict) and nested.get("code"):  # Identity, Catalog y Gateway
            return ApiError(
                status,
                str(nested["code"]),
                str(nested.get("message") or ""),
                str(nested.get("request_id") or request_id),
                retry_after,
            )
        if isinstance(payload.get("code"), str):  # Ticketing (formato plano)
            return ApiError(
                status,
                payload["code"],
                str(payload.get("message") or ""),
                str(payload.get("request_id") or request_id),
                retry_after,
            )
        if "detail" in payload:  # validación de FastAPI sin el wrapper del servicio
            return ApiError(status, "VALIDATION_ERROR", "Datos inválidos.", request_id, retry_after)

    return ApiError(status, "UNEXPECTED_RESPONSE", "Respuesta inesperada del servidor.", request_id, retry_after)


def transport_error(exc: httpx.HTTPError, request_id: str) -> ApiError:
    """Falla de red hacia el Gateway: timeout (504) o conexión (503)."""
    if isinstance(exc, httpx.TimeoutException):
        return ApiError(504, "UPSTREAM_TIMEOUT", "El Gateway no respondió a tiempo.", request_id)
    return ApiError(503, "UPSTREAM_UNAVAILABLE", "No se pudo conectar con el Gateway.", request_id)


def friendly_message(error: ApiError) -> str:
    """Mensaje en español para el usuario; los códigos desconocidos muestran uno genérico más el original."""
    known = MESSAGES.get(error.code)
    if known:
        return known
    return f"{GENERIC_MESSAGE} ({error.message})" if error.message else GENERIC_MESSAGE

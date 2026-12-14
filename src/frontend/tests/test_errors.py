"""Normalización de errores del backend (spec web-gateway-client)."""

import json

import httpx
import pytest

from web_app.errors import ApiError, friendly_message, normalize_error, transport_error

OWN_ID = "id-propio-de-la-web"


def _normalize(status, body, headers=None):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return normalize_error(status, httpx.Headers(headers or {}), raw, OWN_ID)


def test_error_con_formato_anidado():
    """GIVEN {"error": {...}} de Catalog WHEN se normaliza THEN conserva estado, código y request_id."""
    err = _normalize(409, {"error": {"code": "SECTION_ALREADY_EXISTS", "message": "ya existe", "request_id": "r1"}})
    assert (err.status, err.code, err.message, err.request_id) == (409, "SECTION_ALREADY_EXISTS", "ya existe", "r1")


def test_error_con_formato_plano_de_ticketing():
    """GIVEN {code, message, request_id} plano de Ticketing WHEN se normaliza THEN produce la misma estructura."""
    err = _normalize(409, {"code": "SEAT_UNAVAILABLE", "message": "no disponible", "request_id": "r2"})
    assert (err.status, err.code, err.message, err.request_id) == (409, "SEAT_UNAVAILABLE", "no disponible", "r2")


def test_ambos_formatos_producen_la_misma_estructura():
    anidado = _normalize(404, {"error": {"code": "X", "message": "m", "request_id": "r"}})
    plano = _normalize(404, {"code": "X", "message": "m", "request_id": "r"})
    assert (anidado.status, anidado.code, anidado.message, anidado.request_id) == (
        plano.status,
        plano.code,
        plano.message,
        plano.request_id,
    )


def test_sin_request_id_en_el_cuerpo_usa_el_propio():
    err = _normalize(422, {"error": {"code": "VALIDATION_ERROR", "message": "m"}})
    assert err.request_id == OWN_ID


def test_cuerpo_html_no_falla():
    """GIVEN un 502 con cuerpo HTML WHEN se normaliza THEN UNEXPECTED_RESPONSE con el estado y el request_id propio."""
    err = _normalize(502, b"<html><body>Bad Gateway</body></html>")
    assert (err.status, err.code, err.request_id) == (502, "UNEXPECTED_RESPONSE", OWN_ID)


@pytest.mark.parametrize("cuerpo", [b"", b"   ", b"null", b"[1, 2]", b'"texto"', b'{"error": "plano"}', b"\xff\xfe"])
def test_cuerpos_inesperados_no_fallan(cuerpo):
    err = _normalize(500, cuerpo)
    assert err.code == "UNEXPECTED_RESPONSE"
    assert err.status == 500
    assert err.request_id == OWN_ID


def test_detail_de_validacion_de_fastapi():
    err = _normalize(422, {"detail": [{"loc": ["body", "email"], "msg": "campo requerido", "type": "missing"}]})
    assert (err.status, err.code, err.request_id) == (422, "VALIDATION_ERROR", OWN_ID)


def test_retry_after_numerico():
    err = _normalize(503, {"error": {"code": "PAYMENTS_UNAVAILABLE", "message": "m", "request_id": "r"}}, {"Retry-After": "7"})
    assert err.retry_after == 7


@pytest.mark.parametrize("valor", ["", "abc", "-3", "0", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_retry_after_invalido_se_ignora(valor):
    err = _normalize(503, {"error": {"code": "X", "message": "m", "request_id": "r"}}, {"Retry-After": valor})
    assert err.retry_after is None


def test_timeout_de_transporte_es_504():
    err = transport_error(httpx.ReadTimeout("lento"), OWN_ID)
    assert (err.status, err.code, err.request_id) == (504, "UPSTREAM_TIMEOUT", OWN_ID)


def test_error_de_conexion_es_503():
    err = transport_error(httpx.ConnectError("rechazada"), OWN_ID)
    assert (err.status, err.code, err.request_id) == (503, "UPSTREAM_UNAVAILABLE", OWN_ID)


def test_api_error_es_una_excepcion_con_str_util():
    err = ApiError(409, "SEAT_UNAVAILABLE", "no disponible", "r")
    assert isinstance(err, Exception)
    assert "SEAT_UNAVAILABLE" in str(err)


def test_mensaje_en_espanol_para_asiento_no_disponible():
    """GIVEN 409 SEAT_UNAVAILABLE WHEN la web lo muestra THEN indica que debe elegir otros asientos."""
    texto = friendly_message(ApiError(409, "SEAT_UNAVAILABLE", "x", "r")).lower()
    assert "asientos" in texto
    assert "ya no está disponible" in texto
    assert "elegir otros" in texto or "elegí otros" in texto


@pytest.mark.parametrize(
    "codigo",
    [
        "UNAUTHENTICATED",
        "FORBIDDEN",
        "INVALID_CREDENTIALS",
        "EMAIL_ALREADY_EXISTS",
        "SEAT_UNAVAILABLE",
        "ZONE_SOLD_OUT",
        "SEAT_NOT_FOUND",
        "ZONE_NOT_FOUND",
        "LIMIT_EXCEEDED",
        "HOLD_EXPIRED",
        "HOLD_NOT_FOUND",
        "STALE_VERSION",
        "HOLD_HAS_ORDER",
        "IDEMPOTENCY_IN_PROGRESS",
        "IDEMPOTENCY_KEY_REUSED",
        "PAYMENTS_UNAVAILABLE",
        "SECTION_ALREADY_EXISTS",
        "REFUND_INVALID_STATE",
        "USER_NOT_FOUND",
        "LAST_ADMIN_PROTECTED",
        "ADMISSION_REQUIRED",
        "QUEUE_UNAVAILABLE",
        "NOT_IN_QUEUE",
        "QUEUE_NOT_REQUIRED",
        "TOO_MANY_REQUESTS",
        "UPSTREAM_UNAVAILABLE",
        "UPSTREAM_TIMEOUT",
    ],
)
def test_los_codigos_conocidos_tienen_mensaje_propio(codigo):
    err = ApiError(400, codigo, "mensaje-original-del-backend", "r")
    assert "mensaje-original-del-backend" not in friendly_message(err)


def test_mensaje_en_espanol_para_ultimo_administrador_activo():
    texto = friendly_message(ApiError(409, "LAST_ADMIN_PROTECTED", "last admin", "r")).lower()
    assert "último administrador" in texto


def test_mensaje_en_espanol_para_usuario_no_encontrado():
    texto = friendly_message(ApiError(404, "USER_NOT_FOUND", "not found", "r")).lower()
    assert "usuario" in texto


def test_mensajes_en_espanol_para_sala_de_espera():
    assert "sala de espera" in friendly_message(ApiError(403, "ADMISSION_REQUIRED", "req", "r")).lower()
    assert "sala de espera" in friendly_message(ApiError(503, "QUEUE_UNAVAILABLE", "down", "r")).lower()


def test_codigo_desconocido_muestra_un_mensaje_generico_con_el_original():
    """GIVEN un código que la web no conoce WHEN la web lo muestra THEN mensaje genérico más el original."""
    texto = friendly_message(ApiError(418, "CODIGO_NUEVO", "detalle del backend", "r"))
    assert "No pudimos completar la operación" in texto
    assert "detalle del backend" in texto


def test_codigo_desconocido_sin_mensaje_solo_el_generico():
    assert friendly_message(ApiError(418, "CODIGO_NUEVO", "", "r")) == "No pudimos completar la operación."

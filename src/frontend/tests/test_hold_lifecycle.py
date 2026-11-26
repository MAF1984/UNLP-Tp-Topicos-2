"""Idempotencia, confirmación, liberación y vencimiento del hold (spec web-ticket-purchase)."""

import re
import uuid
from urllib.parse import urlsplit

import pytest

from tests.purchase_support import (
    EVENT_ID,
    HOLD_ID,
    ORDER_ID,
    configure_event,
    iso,
    order_payload,
    put_hold,
    session_value,
)
from web_app.errors import ApiError

DETAIL = f"/events/{EVENT_ID}"


def _html(resp):
    return resp.get_data(as_text=True)


def _error(status, code, retry_after=None):
    return ApiError(status, code, "m", "rid", retry_after)


def _clave(resp):
    return re.search(r'name="idempotency_key" value="([^"]+)"', _html(resp)).group(1)


def _confirmar(client, key=None):
    return client.post("/hold/confirm", data={"idempotency_key": key or str(uuid.uuid4())})


@pytest.fixture
def cliente(client, sign_in, fake_gateway):
    configure_event(fake_gateway)
    sign_in(client, role="client")
    put_hold(client)
    return client


# --- Página del hold y cuenta regresiva ---


def test_la_pagina_del_hold_trae_una_clave_oculta_uuid_v4_y_cambia_en_cada_render(cliente):
    claves = {_clave(cliente.get("/hold")) for _ in range(2)}
    assert len(claves) == 2
    assert all(uuid.UUID(c).version == 4 for c in claves)


def test_la_cuenta_regresiva_se_basa_en_held_until(cliente):
    """GIVEN un hold que vence en 600 s WHEN se abre la página THEN muestra el tiempo restante y el instante de vencimiento."""
    put_hold(cliente, held_until=iso(600))
    html = _html(cliente.get("/hold"))
    assert re.search(r'data-until="\d{4}-\d{2}-\d{2}T[\d:]+Z"', html)
    restante = re.search(r'data-remaining="(\d+)"', html)
    assert 590 <= int(restante.group(1)) <= 600
    assert re.search(r"\b(9|10):[0-5]\d\b", html)  # mm:ss renderizado en el servidor


def test_un_hold_vencido_se_limpia_al_abrir_la_pagina_y_ofrece_volver_al_evento(cliente):
    """GIVEN un hold cuyo held_until ya pasó WHEN el cliente abre la página THEN se limpia la sesión y se informa."""
    put_hold(cliente, held_until=iso(-5))
    resp = cliente.get("/hold")
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == DETAIL
    assert session_value(cliente, "active_hold") is None
    assert "reserva venció" in _html(cliente.get(DETAIL))


# --- Confirmación con Idempotency-Key ---


def test_confirmar_envia_la_clave_del_formulario_y_el_hold_de_la_sesion(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = order_payload()
    clave = str(uuid.uuid4())
    resp = _confirmar(cliente, clave)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == f"/orders/{ORDER_ID}"
    assert fake_gateway.calls_to("create_order") == [{"hold_id": HOLD_ID, "idempotency_key": clave}]


def test_doble_envio_del_formulario_usa_la_misma_clave_y_lleva_a_la_misma_orden(cliente, fake_gateway):
    """GIVEN el formulario con su clave WHEN el usuario lo envía dos veces seguidas THEN ambas llamadas llevan la misma clave."""
    fake_gateway.responses["create_order"] = order_payload()
    clave = str(uuid.uuid4())
    primero, segundo = _confirmar(cliente, clave), _confirmar(cliente, clave)
    llamadas = fake_gateway.calls_to("create_order")
    assert [c["idempotency_key"] for c in llamadas] == [clave, clave]
    assert [c["hold_id"] for c in llamadas] == [HOLD_ID, HOLD_ID]
    assert primero.headers["Location"] == segundo.headers["Location"]
    assert len(session_value(cliente, "orders")) == 1  # no se duplica el registro de la orden


@pytest.mark.parametrize("clave", ["", "no-es-un-uuid", "12345", "00000000-0000-0000-0000-000000000000x"])
def test_una_clave_invalida_o_ausente_se_regenera_sin_llamar_con_ella(cliente, fake_gateway, clave):
    fake_gateway.responses["create_order"] = order_payload()
    cliente.post("/hold/confirm", data={"idempotency_key": clave})
    usada = fake_gateway.calls_to("create_order")[0]["idempotency_key"]
    assert usada != clave and uuid.UUID(usada).version == 4


def test_confirmar_sin_clave_en_el_formulario_tambien_se_regenera(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = order_payload()
    cliente.post("/hold/confirm", data={})
    assert uuid.UUID(fake_gateway.calls_to("create_order")[0]["idempotency_key"]).version == 4


def test_la_orden_creada_se_registra_en_la_sesion_y_el_hold_queda_marcado(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = order_payload()
    _confirmar(cliente)
    (orden,) = session_value(cliente, "orders")
    assert orden["order_id"] == ORDER_ID and orden["event_id"] == EVENT_ID
    assert orden["event_title"] == "Festival de Jazz de La Plata"
    assert orden["labels"]["zone"] and orden["created_at"] > 0
    assert session_value(cliente, "active_hold")["order_id"] == ORDER_ID


def test_la_pagina_del_hold_ya_confirmado_lleva_a_su_orden(cliente, fake_gateway):
    put_hold(cliente, order_id=ORDER_ID)
    resp = cliente.get("/hold")
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == f"/orders/{ORDER_ID}"


def test_confirmar_sin_hold_activo_vuelve_al_inicio(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    resp = _confirmar(client)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/"
    assert fake_gateway.calls_to("create_order") == []


@pytest.mark.parametrize("codigo", ["HOLD_EXPIRED", "HOLD_NOT_FOUND"])
def test_hold_vencido_o_inexistente_al_confirmar_limpia_la_sesion_y_ofrece_volver(cliente, fake_gateway, codigo):
    """GIVEN el Gateway responde 409 HOLD_EXPIRED WHEN se confirma THEN se borra el hold y se ofrece volver al evento."""
    fake_gateway.responses["create_order"] = _error(409 if codigo == "HOLD_EXPIRED" else 404, codigo)
    resp = _confirmar(cliente)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == DETAIL
    assert session_value(cliente, "active_hold") is None
    assert session_value(cliente, "orders") in (None, [])
    assert "reserva" in _html(cliente.get(DETAIL)).lower()


def test_pagos_no_disponible_conserva_el_hold_la_clave_y_muestra_la_espera(cliente, fake_gateway):
    """WHEN el Gateway responde 503 PAYMENTS_UNAVAILABLE con Retry-After THEN conserva el hold y muestra los segundos."""
    fake_gateway.responses["create_order"] = _error(503, "PAYMENTS_UNAVAILABLE", retry_after=5)
    clave = str(uuid.uuid4())
    resp = _confirmar(cliente, clave)
    html = _html(resp)
    assert resp.status_code == 503
    assert "no podemos aceptar compras" in html.lower() and "5 segundos" in html
    assert _clave(resp) == clave
    assert session_value(cliente, "active_hold")["hold_id"] == HOLD_ID
    assert session_value(cliente, "active_hold")["order_id"] is None


@pytest.mark.parametrize("error", [_error(503, "UPSTREAM_UNAVAILABLE"), _error(504, "UPSTREAM_TIMEOUT")])
def test_una_falla_de_transporte_al_confirmar_conserva_hold_y_clave(cliente, fake_gateway, error):
    fake_gateway.responses["create_order"] = error
    clave = str(uuid.uuid4())
    resp = _confirmar(cliente, clave)
    assert resp.status_code == 503
    assert _clave(resp) == clave
    assert session_value(cliente, "active_hold") is not None


def test_operacion_en_curso_al_confirmar_conserva_la_clave(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = _error(409, "IDEMPOTENCY_IN_PROGRESS", retry_after=2)
    clave = str(uuid.uuid4())
    resp = _confirmar(cliente, clave)
    assert resp.status_code == 409
    assert "2 segundos" in _html(resp) and _clave(resp) == clave


def test_clave_reutilizada_al_confirmar_genera_clave_nueva(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = _error(422, "IDEMPOTENCY_KEY_REUSED")
    clave = str(uuid.uuid4())
    resp = _confirmar(cliente, clave)
    assert resp.status_code == 422 and _clave(resp) != clave


def test_un_401_al_confirmar_se_trata_como_sesion_vencida(cliente, fake_gateway):
    fake_gateway.responses["create_order"] = _error(401, "UNAUTHENTICATED")
    resp = _confirmar(cliente)
    assert urlsplit(resp.headers["Location"]).path == "/login"


# --- Liberación con If-Match ---


def test_liberar_envia_la_version_guardada_en_if_match_y_limpia_el_hold(cliente, fake_gateway):
    """GIVEN un hold con versión 3 WHEN se libera y el Gateway responde 200 THEN If-Match 3 y el hold se borra."""
    put_hold(cliente, version=3)
    fake_gateway.responses["release_hold"] = {"hold_id": HOLD_ID, "status": "RELEASED", "version": 4}
    resp = cliente.post("/hold/release")
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == DETAIL
    assert fake_gateway.calls_to("release_hold") == [{"hold_id": HOLD_ID, "version": 3, "idempotency_key": None}]
    assert session_value(cliente, "active_hold") is None
    assert "reserva liberada" in _html(cliente.get(DETAIL)).lower()


@pytest.mark.parametrize(
    ("estado", "codigo", "texto"),
    [
        (409, "STALE_VERSION", "cambió"),
        (409, "HOLD_HAS_ORDER", "orden en curso"),
        (404, "HOLD_NOT_FOUND", "venció"),
    ],
)
def test_liberar_con_conflicto_informa_limpia_la_sesion_y_vuelve_al_evento(cliente, fake_gateway, estado, codigo, texto):
    fake_gateway.responses["release_hold"] = _error(estado, codigo)
    resp = cliente.post("/hold/release")
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == DETAIL
    assert texto in _html(cliente.get(DETAIL)).lower()
    assert session_value(cliente, "active_hold") is None


def test_liberar_sin_hold_activo_no_llama_al_gateway(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    resp = client.post("/hold/release")
    assert resp.status_code == 302
    assert fake_gateway.calls_to("release_hold") == []


def test_una_falla_de_transporte_al_liberar_conserva_el_hold(cliente, fake_gateway):
    fake_gateway.responses["release_hold"] = _error(503, "UPSTREAM_UNAVAILABLE")
    assert cliente.post("/hold/release").status_code == 503
    assert session_value(cliente, "active_hold") is not None


# --- Acceso ---


@pytest.mark.parametrize(("metodo", "ruta"), [("get", "/hold"), ("post", "/hold/confirm"), ("post", "/hold/release")])
def test_un_visitante_no_accede_al_hold(client, fake_gateway, metodo, ruta):
    resp = getattr(client, metodo)(ruta)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/login"
    assert fake_gateway.calls == []


@pytest.mark.parametrize(("metodo", "ruta"), [("get", "/hold"), ("post", "/hold/confirm"), ("post", "/hold/release")])
def test_un_owner_no_accede_al_hold(client, sign_in, fake_gateway, metodo, ruta):
    sign_in(client, role="event_owner")
    assert getattr(client, metodo)(ruta).status_code == 403
    assert fake_gateway.calls == []

"""Selección y creación del hold (spec web-ticket-purchase)."""

import re
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.purchase_support import (
    EVENT_ID,
    HOLD_ID,
    SEAT_ID,
    SECTION_GEN,
    TITLE,
    configure_event,
    hold_response,
    iso,
    put_hold,
    selection_form,
    session_value,
)
from web_app.errors import ApiError

DETAIL = f"/events/{EVENT_ID}"
HOLD_URL = f"/events/{EVENT_ID}/hold"


def _html(resp):
    return resp.get_data(as_text=True)


def _error(status, code, retry_after=None):
    return ApiError(status, code, "m", "rid", retry_after)


@pytest.fixture
def cliente(client, sign_in, fake_gateway):
    configure_event(fake_gateway)
    sign_in(client, role="client")
    return client


def _hold_calls(fake):
    return fake.calls_to("create_hold")


# --- Quién ve y quién puede comprar ---


def test_el_visitante_no_ve_el_formulario_y_se_le_ofrece_ingresar(client, fake_gateway):
    configure_event(fake_gateway)
    html = _html(client.get(DETAIL))
    assert 'name="seat"' not in html
    assert 'name="idempotency_key"' not in html
    assert "Ingresá para comprar" in html
    assert f"/login?next=%2Fevents%2F{EVENT_ID}" in html or f"/login?next=/events/{EVENT_ID}" in html


def test_un_visitante_que_intenta_retener_va_al_login_y_vuelve_al_evento(client, fake_gateway):
    """GIVEN un visitante sin sesión WHEN intenta retener THEN va al login y después vuelve al detalle."""
    resp = client.post(HOLD_URL, data=selection_form())
    destino = urlsplit(resp.headers["Location"])
    assert resp.status_code == 302
    assert destino.path == "/login"
    assert parse_qs(destino.query) == {"next": [DETAIL]}
    assert fake_gateway.calls == []


def test_el_cliente_ve_el_formulario_de_seleccion_con_una_clave_oculta(cliente):
    html = _html(cliente.get(DETAIL))
    assert html.count('name="seat"') == 6
    assert f'name="zone_{SECTION_GEN}"' in html
    assert f'action="{HOLD_URL}"' in html
    clave = re.search(r'name="idempotency_key" value="([^"]+)"', html).group(1)
    assert uuid.UUID(clave).version == 4
    assert re.findall(r'data-seat="([A-Z]\d)"', html) == ["A1", "A2", "A3", "B1", "B2", "B3"]


def test_cada_render_del_formulario_trae_una_clave_distinta(cliente):
    claves = {re.search(r'name="idempotency_key" value="([^"]+)"', _html(cliente.get(DETAIL))).group(1) for _ in range(3)}
    assert len(claves) == 3


def test_un_event_owner_no_ve_controles_de_seleccion_ni_de_compra(client, sign_in, fake_gateway):
    """GIVEN un usuario event_owner WHEN abre el detalle THEN no hay controles de selección ni de compra."""
    configure_event(fake_gateway)
    sign_in(client, role="event_owner")
    html = _html(client.get(DETAIL))
    assert 'name="seat"' not in html and "idempotency_key" not in html
    assert "Retener" not in html and "Ingresá para comprar" not in html


def test_un_event_owner_que_envia_el_formulario_recibe_403(client, sign_in, fake_gateway):
    sign_in(client, role="event_owner")
    resp = client.post(HOLD_URL, data=selection_form())
    assert resp.status_code == 403
    assert _hold_calls(fake_gateway) == []


# --- Selección inválida: no se llama al Gateway ---


def test_seleccion_vacia_avisa_y_no_llama_al_gateway(cliente, fake_gateway):
    """WHEN el cliente envía la selección sin asientos ni zonas THEN avisa y no llama al Gateway."""
    fake_gateway.calls.clear()
    resp = cliente.post(HOLD_URL, data={"idempotency_key": str(uuid.uuid4())})
    assert resp.status_code == 302
    assert urlsplit(resp.headers["Location"]).path == DETAIL
    assert fake_gateway.calls == []
    assert "al menos una entrada" in _html(cliente.get(DETAIL))


@pytest.mark.parametrize("cantidad", ["abc", "-1", "1.5", "99999999999"])
def test_una_cantidad_de_zona_invalida_se_rechaza_sin_llamar_al_gateway(cliente, fake_gateway, cantidad):
    fake_gateway.calls.clear()
    cliente.post(HOLD_URL, data=selection_form(seats=(), zone_quantity=cantidad))
    assert fake_gateway.calls == []
    assert "cantidad" in _html(cliente.get(DETAIL)).lower()


def test_una_cantidad_cero_equivale_a_no_elegir_la_zona(cliente, fake_gateway):
    fake_gateway.calls.clear()
    cliente.post(HOLD_URL, data=selection_form(seats=(), zone_quantity=0))
    assert fake_gateway.calls == []


def test_un_id_de_asiento_invalido_se_rechaza(cliente, fake_gateway):
    fake_gateway.calls.clear()
    cliente.post(HOLD_URL, data={"idempotency_key": str(uuid.uuid4()), "seat": ["../../x"]})
    assert fake_gateway.calls == []


# --- Hold exitoso ---


def test_hold_exitoso_guarda_el_hold_en_la_sesion_y_lleva_a_su_pagina(cliente, fake_gateway):
    """GIVEN 2 asientos y 3 entradas de zona WHEN el Gateway responde 201 THEN guarda el hold y va a su página."""
    fake_gateway.responses["create_hold"] = hold_response(version=1, held_until=iso(600))
    form = selection_form(key=str(uuid.uuid4()), seats=("A1", "B2"), zone_quantity=3)
    resp = cliente.post(HOLD_URL, data=form)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/hold"
    (llamada,) = _hold_calls(fake_gateway)
    assert llamada["idempotency_key"] == form["idempotency_key"]
    assert llamada["payload"] == {
        "event_id": EVENT_ID,
        "seat_ids": [SEAT_ID["A1"], SEAT_ID["B2"]],
        "zones": [{"section_id": SECTION_GEN, "quantity": 3}],
    }
    hold = session_value(cliente, "active_hold")
    assert (hold["hold_id"], hold["version"], hold["event_id"]) == (HOLD_ID, 1, EVENT_ID)
    assert hold["held_until"] == fake_gateway.responses["create_hold"]["held_until"]
    assert hold["labels"]["seat"] == {
        SEAT_ID["A1"]: "Platea Baja, fila A, asiento 1",
        SEAT_ID["B2"]: "Platea Baja, fila B, asiento 2",
    }
    assert hold["labels"]["zone"] == {SECTION_GEN: "Campo"}
    assert hold["order_id"] is None


def test_la_pagina_del_hold_muestra_etiquetas_zona_cantidad_y_total(cliente, fake_gateway):
    fake_gateway.responses["create_hold"] = hold_response()
    cliente.post(HOLD_URL, data=selection_form(seats=("A1", "B2"), zone_quantity=3))
    html = _html(cliente.get("/hold"))
    assert "Platea Baja, fila A, asiento 1" in html and "Platea Baja, fila B, asiento 2" in html
    assert "Campo" in html and "× 3" in html
    assert "45.000,00 ARS" in html  # 2 x 15.000 + 3 x 5.000
    assert TITLE in html


def test_solo_asientos_o_solo_zona_tambien_funciona(cliente, fake_gateway):
    fake_gateway.responses["create_hold"] = hold_response()
    cliente.post(HOLD_URL, data=selection_form(seats=(), zone_quantity=2))
    assert _hold_calls(fake_gateway)[0]["payload"] == {
        "event_id": EVENT_ID, "zones": [{"section_id": SECTION_GEN, "quantity": 2}]}


def test_la_pagina_de_hold_sin_hold_activo_redirige_al_inicio(cliente):
    resp = cliente.get("/hold")
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/"


# --- Conflictos de inventario ---


def _post_con_error(cliente, fake_gateway, error, **form_kwargs):
    fake_gateway.responses["create_hold"] = error
    form = selection_form(key=str(uuid.uuid4()), seats=("A1", "B2"), zone_quantity=3, **form_kwargs)
    return form, cliente.post(HOLD_URL, data=form)


def _clave_del_formulario(resp):
    return re.search(r'name="idempotency_key" value="([^"]+)"', _html(resp)).group(1)


def test_asiento_no_disponible_vuelve_a_la_seleccion_con_clave_nueva_y_sin_hold(cliente, fake_gateway):
    """WHEN el Gateway responde 409 SEAT_UNAVAILABLE THEN mensaje claro, selección conservada y clave nueva."""
    form, resp = _post_con_error(cliente, fake_gateway, _error(409, "SEAT_UNAVAILABLE"))
    html = _html(resp)
    assert resp.status_code == 409
    assert "ya no está disponible" in html and "elegir otros asientos" in html
    assert re.search(rf'value="{SEAT_ID["A1"]}"[^>]*checked', html)
    assert re.search(rf'value="{SEAT_ID["B2"]}"[^>]*checked', html)
    assert not re.search(rf'value="{SEAT_ID["A2"]}"[^>]*checked', html)
    assert re.search(rf'name="zone_{SECTION_GEN}"[^>]*value="3"', html)
    nueva = _clave_del_formulario(resp)
    assert nueva != form["idempotency_key"] and uuid.UUID(nueva).version == 4
    assert session_value(cliente, "active_hold") is None


def test_zona_agotada_vuelve_a_la_seleccion(cliente, fake_gateway):
    _, resp = _post_con_error(cliente, fake_gateway, _error(409, "ZONE_SOLD_OUT"))
    assert resp.status_code == 409
    assert "se agotó" in _html(resp)
    assert session_value(cliente, "active_hold") is None


def test_limite_excedido_indica_el_maximo_permitido(cliente, fake_gateway):
    """WHEN el Gateway responde 422 LIMIT_EXCEEDED THEN vuelve a la selección indicando el máximo."""
    form, resp = _post_con_error(cliente, fake_gateway, _error(422, "LIMIT_EXCEEDED"))
    html = _html(resp)
    assert resp.status_code == 422
    assert "máximo" in html.lower()
    assert "Platea Baja: 6" in html and "Campo: 8" in html
    assert _clave_del_formulario(resp) != form["idempotency_key"]


@pytest.mark.parametrize("codigo", ["SEAT_NOT_FOUND", "ZONE_NOT_FOUND"])
def test_evento_no_sembrado_informa_venta_no_habilitada_y_no_guarda_hold(cliente, fake_gateway, codigo):
    """GIVEN un evento de Catalog sin inventario en Ticketing WHEN el Gateway responde 404 THEN venta no habilitada."""
    fake_gateway.responses["create_hold"] = _error(404, codigo)
    resp = cliente.post(HOLD_URL, data=selection_form(zone_quantity=1))
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == DETAIL
    assert "todavía no está habilitada" in _html(cliente.get(DETAIL))
    assert session_value(cliente, "active_hold") is None


def test_operacion_en_curso_conserva_la_clave_y_muestra_la_espera(cliente, fake_gateway):
    """WHEN el Gateway responde 409 IDEMPOTENCY_IN_PROGRESS con Retry-After THEN misma clave y segundos de espera."""
    form, resp = _post_con_error(cliente, fake_gateway, _error(409, "IDEMPOTENCY_IN_PROGRESS", retry_after=3))
    html = _html(resp)
    assert resp.status_code == 409
    assert "3 segundos" in html and "sigue en proceso" in html
    assert _clave_del_formulario(resp) == form["idempotency_key"]


@pytest.mark.parametrize("error", [_error(503, "UPSTREAM_UNAVAILABLE"), _error(504, "UPSTREAM_TIMEOUT")])
def test_una_falla_de_transporte_conserva_la_clave_porque_el_resultado_es_incierto(cliente, fake_gateway, error):
    form, resp = _post_con_error(cliente, fake_gateway, error)
    assert resp.status_code == 503
    assert _clave_del_formulario(resp) == form["idempotency_key"]
    assert session_value(cliente, "active_hold") is None


def test_clave_reutilizada_con_otro_cuerpo_genera_una_clave_nueva(cliente, fake_gateway):
    form, resp = _post_con_error(cliente, fake_gateway, _error(422, "IDEMPOTENCY_KEY_REUSED"))
    assert resp.status_code == 422
    assert _clave_del_formulario(resp) != form["idempotency_key"]


def test_un_401_del_gateway_se_trata_como_sesion_vencida(cliente, fake_gateway):
    fake_gateway.responses["create_hold"] = _error(401, "UNAUTHENTICATED")
    resp = cliente.post(HOLD_URL, data=selection_form())
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/login"
    assert "sesión expiró" in _html(cliente.get("/login"))


# --- Un solo hold activo por sesión ---


def test_con_un_hold_vigente_no_se_crea_otro(cliente, fake_gateway):
    """GIVEN un hold activo vigente WHEN el cliente envía otra selección THEN no se llama al Gateway."""
    put_hold(cliente)
    resp = cliente.post(HOLD_URL, data=selection_form())
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/hold"
    assert _hold_calls(fake_gateway) == []
    assert "reserva activa" in _html(cliente.get("/hold"))


def test_un_hold_vencido_en_la_sesion_no_bloquea_uno_nuevo(cliente, fake_gateway):
    put_hold(cliente, held_until=iso(-5))
    fake_gateway.responses["create_hold"] = hold_response(hold_id="77777777-7777-4777-8777-777777777777")
    cliente.post(HOLD_URL, data=selection_form())
    assert session_value(cliente, "active_hold")["hold_id"] == "77777777-7777-4777-8777-777777777777"


def test_un_hold_ya_convertido_en_orden_no_bloquea_uno_nuevo(cliente, fake_gateway):
    put_hold(cliente, order_id="66666666-6666-4666-8666-666666666666")
    fake_gateway.responses["create_hold"] = hold_response(hold_id="88888888-8888-4888-8888-888888888888")
    cliente.post(HOLD_URL, data=selection_form())
    assert session_value(cliente, "active_hold")["hold_id"] == "88888888-8888-4888-8888-888888888888"


def test_el_hold_de_otro_evento_tambien_cuenta_como_activo(cliente, fake_gateway):
    put_hold(cliente, event_id="99999999-9999-4999-8999-999999999999")
    cliente.post(HOLD_URL, data=selection_form())
    assert _hold_calls(fake_gateway) == []


def test_sin_formulario_valido_se_genera_una_clave(cliente, fake_gateway):
    """Una clave faltante o inválida se regenera: nunca se llama al Gateway con una clave ausente."""
    fake_gateway.responses["create_hold"] = hold_response()
    cliente.post(HOLD_URL, data={"seat": [SEAT_ID["A1"]]})
    assert uuid.UUID(_hold_calls(fake_gateway)[0]["idempotency_key"]).version == 4

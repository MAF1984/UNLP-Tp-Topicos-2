"""Panel básico del event_owner: eventos propios, creación, secciones y publicación (spec web-owner-events)."""

import re
import time
from urllib.parse import urlsplit

import httpx
import pytest

from tests.purchase_support import EVENT_ID, SECTION_GEN, SECTION_NUM, TITLE, event_payload
from web_app import create_app
from web_app.errors import ApiError
from web_app.gateway_client import HttpxGatewayClient
from web_app.owner_forms import (
    OwnerFormError,
    parse_capacity,
    parse_participants,
    parse_price_cents,
    parse_rows,
    parse_utc_datetime,
)
from web_app.session_store import Tokens

LIST = "/owner/events"
NEW = "/owner/events/new"
PAGE = f"/owner/events/{EVENT_ID}"
SECTIONS = f"{PAGE}/sections"
PUBLISH = f"{PAGE}/publish"


def _html(resp):
    return resp.get_data(as_text=True)


def _error(status, code, message="detalle", retry_after=None):
    return ApiError(status, code, message, "rid", retry_after)


@pytest.fixture
def owner(client, sign_in):
    sign_in(client, role="event_owner", email="owner@ejemplo.com")
    return client


def _draft(**extra):
    return event_payload(status="DRAFT", sections=[], **extra)


def _event_form(**over):
    data = {
        "title": TITLE, "description": "Una noche de jazz", "category": "Música",
        "starts_at": "2027-03-01T20:00", "ends_at": "2027-03-01T23:00",
        "venue_name": "Teatro Coliseo", "venue_address": "Calle 1 N° 100", "venue_city": "La Plata",
        "participants": "Banda X:Músico",
    }
    return {**data, **over}


# --- Listado de eventos propios ---


def test_el_listado_pide_mis_eventos_y_muestra_el_estado_de_cada_uno(owner, fake_gateway):
    """GIVEN un owner con un evento DRAFT y otro PUBLISHED WHEN abre su panel THEN los lista con su estado."""
    fake_gateway.responses["list_my_events"] = {
        "items": [event_payload(status="DRAFT", title="Borrador 1"), event_payload(status="PUBLISHED", title="Publicado 1")],
        "total": 2, "page": 1, "page_size": 20,
    }
    html = _html(owner.get(LIST))
    assert fake_gateway.calls_to("list_my_events") == [{"status": None, "page": 1, "page_size": 20}]
    assert "Borrador 1" in html and "Publicado 1" in html
    assert "Borrador" in html and "Publicado" in html
    assert f'href="{PAGE}"' in html
    assert f'href="{NEW}"' in html


def test_el_listado_filtra_por_estado_y_ignora_estados_invalidos(owner, fake_gateway):
    fake_gateway.responses["list_my_events"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    owner.get(f"{LIST}?status=PUBLISHED")
    owner.get(f"{LIST}?status=CUALQUIERA")
    assert [c["status"] for c in fake_gateway.calls_to("list_my_events")] == ["PUBLISHED", None]


def test_el_listado_pagina_y_conserva_el_filtro(owner, fake_gateway):
    fake_gateway.responses["list_my_events"] = {"items": [_draft()], "total": 45, "page": 1, "page_size": 20}
    html = _html(owner.get(f"{LIST}?status=DRAFT"))
    siguiente = re.search(r'href="([^"]*page=2[^"]*)"', html).group(1).replace("&amp;", "&")
    assert siguiente.startswith(LIST) and "status=DRAFT" in siguiente


def test_el_listado_vacio_invita_a_crear_el_primer_evento(owner, fake_gateway):
    fake_gateway.responses["list_my_events"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    assert "Todavía no creaste eventos" in _html(owner.get(LIST))


def test_el_panel_esta_vedado_a_clientes_y_visitantes(client, sign_in, fake_gateway):
    """GIVEN un usuario client WHEN abre el panel del owner THEN 403 sin llamar al Gateway."""
    assert client.get(LIST).status_code == 302
    sign_in(client, role="client")
    for ruta in (LIST, NEW, PAGE):
        assert client.get(ruta).status_code == 403
    for ruta in (NEW, SECTIONS, PUBLISH):
        assert client.post(ruta, data={}).status_code == 403
    assert fake_gateway.calls == []


# --- Creación de un evento ---


def test_el_formulario_de_evento_aclara_que_las_fechas_son_utc(owner):
    html = _html(owner.get(NEW))
    for campo in ("title", "description", "category", "starts_at", "ends_at", "venue_name", "venue_address", "venue_city", "participants"):
        assert f'name="{campo}"' in html
    assert html.count("(UTC)") >= 2
    assert "nombre:rol" in html


def test_creacion_exitosa_envia_el_payload_convertido_y_redirige_al_evento(owner, fake_gateway):
    """GIVEN datos válidos y un participante 'Banda X:Músico' WHEN el Gateway responde 201 THEN va al evento en DRAFT."""
    fake_gateway.responses["create_event"] = _draft()
    resp = owner.post(NEW, data=_event_form())
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == PAGE
    assert fake_gateway.calls_to("create_event") == [{"payload": {
        "title": TITLE, "description": "Una noche de jazz", "category": "Música",
        "starts_at": "2027-03-01T20:00:00Z", "ends_at": "2027-03-01T23:00:00Z",
        "venue": {"name": "Teatro Coliseo", "address": "Calle 1 N° 100", "city": "La Plata"},
        "participants": [{"name": "Banda X", "role": "Músico"}],
    }}]


def test_los_datos_del_evento_se_recortan_antes_de_enviarse(owner, fake_gateway):
    fake_gateway.responses["create_event"] = _draft()
    owner.post(NEW, data=_event_form(title="  Festival  ", venue_city=" La Plata "))
    payload = fake_gateway.calls_to("create_event")[0]["payload"]
    assert payload["title"] == "Festival" and payload["venue"]["city"] == "La Plata"


def test_creacion_con_sala_de_espera_activa_envia_requires_queue_true(owner, fake_gateway):
    fake_gateway.responses["create_event"] = _draft()
    resp = owner.post(NEW, data=_event_form(requires_queue="on"))
    assert resp.status_code == 302
    assert fake_gateway.calls_to("create_event")[0]["payload"]["requires_queue"] is True


def test_fechas_invalidas_vuelven_al_formulario_sin_llamar_al_gateway(owner, fake_gateway):
    resp = owner.post(NEW, data=_event_form(starts_at="ayer", title="Se conserva"))
    assert resp.status_code == 422
    assert "fecha" in _html(resp).lower() and 'value="Se conserva"' in _html(resp)
    assert fake_gateway.calls == []


def test_participante_mal_formado_vuelve_al_formulario_sin_llamar_al_gateway(owner, fake_gateway):
    resp = owner.post(NEW, data=_event_form(participants="Banda X sin rol"))
    assert resp.status_code == 422
    assert "nombre:rol" in _html(resp) and "Banda X sin rol" in _html(resp)
    assert fake_gateway.calls == []


def test_rechazo_de_validacion_del_gateway_conserva_los_datos_ingresados(owner, fake_gateway):
    """GIVEN ends_at no posterior a starts_at WHEN el Gateway responde 422 THEN el formulario conserva los datos."""
    fake_gateway.responses["create_event"] = _error(422, "VALIDATION_ERROR", "ends_at debe ser posterior a starts_at")
    resp = owner.post(NEW, data=_event_form(ends_at="2027-03-01T19:00", participants="Banda X:Músico\nOtra:Invitada"))
    html = _html(resp)
    assert resp.status_code == 422
    assert "Revisá los datos ingresados" in html and "ends_at debe ser posterior a starts_at" in html
    assert f'value="{TITLE}"' in html and 'value="2027-03-01T19:00"' in html and 'value="La Plata"' in html
    assert "Banda X:Músico\nOtra:Invitada" in html


def test_los_datos_ingresados_se_escapan_al_volver_al_formulario(owner, fake_gateway):
    fake_gateway.responses["create_event"] = _error(422, "VALIDATION_ERROR")
    html = _html(owner.post(NEW, data=_event_form(title='"><script>alert(1)</script>')))
    assert "<script>alert(1)</script>" not in html


def test_un_servicio_caido_al_crear_es_una_pagina_503(owner, fake_gateway):
    fake_gateway.responses["create_event"] = _error(503, "UPSTREAM_UNAVAILABLE")
    assert owner.post(NEW, data=_event_form()).status_code == 503


# --- Página del evento propio ---


def test_la_pagina_del_evento_muestra_secciones_y_formularios_para_un_borrador(owner, fake_gateway):
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    html = _html(owner.get(PAGE))
    assert TITLE in html and "Borrador" in html
    assert "Platea Baja" in html and "15.000,00 ARS" in html and "Campo" in html
    for campo in ("name", "section_type", "price", "capacity", "rows"):
        assert f'name="{campo}"' in html
    assert f'action="{PUBLISH}"' in html and "Publicar evento" in html
    assert 'name="seat"' not in html and "idempotency_key" not in html


def test_un_evento_publicado_avisa_que_la_venta_se_habilita_sola(owner, fake_gateway):
    """GIVEN un evento recién publicado WHEN se muestra THEN avisa que Ticketing habilita la venta sin pasos manuales."""
    fake_gateway.responses["get_event"] = event_payload(status="PUBLISHED")
    html = _html(owner.get(PAGE))
    assert "Publicado" in html
    assert "se habilita en unos segundos" in html and "sembrar" not in html
    assert "Publicar evento" not in html and 'name="section_type"' not in html
    assert 'name="seat"' not in html and "idempotency_key" not in html and "Retener" not in html


def test_un_evento_ajeno_es_403_y_uno_inexistente_es_404(owner, fake_gateway):
    fake_gateway.responses["get_event"] = _error(403, "FORBIDDEN_OWNERSHIP")
    resp = owner.get(PAGE)
    assert resp.status_code == 403 and "otra persona" in _html(resp)
    fake_gateway.responses["get_event"] = _error(404, "EVENT_NOT_FOUND")
    assert owner.get(PAGE).status_code == 404


def test_un_id_de_evento_invalido_es_404_sin_llamar_al_gateway(owner, fake_gateway):
    assert owner.get("/owner/events/no-es-un-uuid").status_code == 404
    assert fake_gateway.calls == []


def test_el_token_de_la_sesion_se_envia_al_ver_un_borrador_propio(base_settings, redis_client):
    """GIVEN un borrador propio WHEN el owner lo abre THEN el Gateway recibe Authorization (para verlo antes de publicar)."""
    vistos = []

    def gateway(request: httpx.Request):
        vistos.append((request.url.path, request.headers.get("Authorization")))
        return httpx.Response(200, json=_draft())

    app = create_app({**base_settings, "SESSION_REDIS": redis_client, "TESTING": True})
    app.extensions["gateway"] = HttpxGatewayClient(
        "http://gateway.test", 10, app.extensions["call_context"], transport=httpx.MockTransport(gateway))
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"], sess["email"] = "event_owner", "owner@ejemplo.com"
        sid = sess.sid
    app.extensions["tokens"].store(sid, Tokens("jwt-del-owner", "refresco", time.time() + 900))
    assert client.get(PAGE).status_code == 200
    assert client.get(f"/events/{EVENT_ID}").status_code == 200
    assert vistos == [(f"/events/{EVENT_ID}", "Bearer jwt-del-owner")] * 2


# --- Alta de secciones ---


def test_alta_de_una_seccion_numerada_convierte_precio_y_filas(owner, fake_gateway):
    """GIVEN NUMERADA 'Platea', precio 15000 y filas A:5 y B:5 WHEN se envía THEN price_cents 1500000 y rows A y B."""
    fake_gateway.responses["add_section"] = {"id": SECTION_NUM}
    resp = owner.post(SECTIONS, data={"name": "Platea", "section_type": "NUMBERED", "price": "15000", "rows": "A:5\nB:5"})
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == PAGE
    assert fake_gateway.calls_to("add_section") == [{"event_id": EVENT_ID, "payload": {
        "name": "Platea", "section_type": "NUMBERED", "price_cents": 1500000,
        "rows": [{"row_label": "A", "count": 5}, {"row_label": "B", "count": 5}],
    }}]


def test_alta_de_una_zona_general(owner, fake_gateway):
    fake_gateway.responses["add_section"] = {"id": SECTION_GEN}
    owner.post(SECTIONS, data={"name": "Campo", "section_type": "GENERAL", "price": "5000", "capacity": "500"})
    assert fake_gateway.calls_to("add_section")[0]["payload"] == {
        "name": "Campo", "section_type": "GENERAL", "price_cents": 500000, "capacity": 500}


def test_tras_agregar_una_seccion_se_avisa_en_la_pagina_del_evento(owner, fake_gateway):
    fake_gateway.responses["add_section"] = {"id": SECTION_GEN}
    fake_gateway.responses["get_event"] = _draft()
    owner.post(SECTIONS, data={"name": "Campo", "section_type": "GENERAL", "price": "5000", "capacity": "500"})
    assert "Sección agregada" in _html(owner.get(PAGE))


def test_nombre_de_seccion_duplicado_vuelve_a_la_pagina_con_el_formulario(owner, fake_gateway):
    """WHEN el Gateway responde 409 SECTION_ALREADY_EXISTS THEN informa que ya existe una sección con ese nombre."""
    fake_gateway.responses["add_section"] = _error(409, "SECTION_ALREADY_EXISTS")
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    resp = owner.post(SECTIONS, data={"name": "Campo", "section_type": "GENERAL", "price": "5000", "capacity": "500"})
    html = _html(resp)
    assert resp.status_code == 409
    assert "Ya existe una sección con ese nombre" in html
    assert 'value="Campo"' in html and 'value="5000"' in html


@pytest.mark.parametrize(
    ("estado", "codigo", "texto"),
    [(409, "EVENT_PUBLISHED_IMMUTABLE_FIELDS", "ya publicado"), (409, "LAYOUT_IMMUTABLE", "ya publicado"), (409, "EVENT_CANCELLED", "cancelado"),
     (422, "SEAT_LIMIT_EXCEEDED", "5000"), (422, "VALIDATION_ERROR", "Revisá los datos")],
)
def test_otros_rechazos_de_secciones_tienen_mensaje_claro(owner, fake_gateway, estado, codigo, texto):
    fake_gateway.responses["add_section"] = _error(estado, codigo)
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    resp = owner.post(SECTIONS, data={"name": "X", "section_type": "GENERAL", "price": "1", "capacity": "5"})
    assert resp.status_code == estado and texto in _html(resp)


@pytest.mark.parametrize(
    "datos",
    [
        {"name": "X", "section_type": "OTRO", "price": "10", "capacity": "5"},
        {"name": "X", "section_type": "GENERAL", "price": "abc", "capacity": "5"},
        {"name": "X", "section_type": "GENERAL", "price": "10", "capacity": "0"},
        {"name": "X", "section_type": "GENERAL", "price": "10", "capacity": "abc"},
        {"name": "X", "section_type": "GENERAL", "price": "10", "capacity": ""},
        {"name": "X", "section_type": "NUMBERED", "price": "10", "rows": ""},
        {"name": "X", "section_type": "NUMBERED", "price": "10", "rows": "A5"},
        {"name": "X", "section_type": "NUMBERED", "price": "10", "rows": "A:0"},
        {"name": "X", "section_type": "NUMBERED", "price": "10", "rows": "A:5001"},
        {"name": "", "section_type": "GENERAL", "price": "10", "capacity": "5"},
    ],
)
def test_una_seccion_invalida_se_rechaza_sin_llamar_al_gateway(owner, fake_gateway, datos):
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    resp = owner.post(SECTIONS, data=datos)
    assert resp.status_code == 422
    assert fake_gateway.calls_to("add_section") == []


def test_una_fila_mal_formada_se_senala_por_su_texto(owner, fake_gateway):
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    html = _html(owner.post(SECTIONS, data={"name": "X", "section_type": "NUMBERED", "price": "10", "rows": "A:5\nB5"}))
    assert "B5" in html and "fila:cantidad" in html


# --- Publicación ---


def test_publicar_llama_al_gateway_y_muestra_el_evento_publicado(owner, fake_gateway):
    """GIVEN un borrador con secciones WHEN el Gateway responde 200 THEN el evento queda PUBLISHED con el aviso de habilitación automática."""
    fake_gateway.responses["publish_event"] = event_payload(status="PUBLISHED")
    fake_gateway.responses["get_event"] = event_payload(status="PUBLISHED")
    resp = owner.post(PUBLISH)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == PAGE
    assert fake_gateway.calls_to("publish_event") == [{"event_id": EVENT_ID}]
    html = _html(owner.get(PAGE))
    assert "Evento publicado" in html and "Publicado" in html
    assert "se habilita en unos segundos" in html and "sembrar" not in html


def test_el_owner_no_ve_controles_de_compra_en_el_evento_publicado(owner, fake_gateway):
    fake_gateway.responses["get_event"] = event_payload(status="PUBLISHED")
    fake_gateway.responses["list_seats"] = []
    for ruta in (PAGE, f"/events/{EVENT_ID}"):
        html = _html(owner.get(ruta))
        assert 'name="seat"' not in html and "idempotency_key" not in html and "Retener" not in html


@pytest.mark.parametrize(
    ("estado", "codigo", "texto"),
    [(422, "EVENT_NOT_PUBLISHABLE", "al menos una sección"), (409, "INVALID_STATE_TRANSITION", "publicado o cancelado"),
     (409, "EVENT_CANCELLED", "cancelado")],
)
def test_una_publicacion_rechazada_explica_el_motivo_y_el_evento_sigue_en_borrador(owner, fake_gateway, estado, codigo, texto):
    """GIVEN un borrador sin secciones WHEN el Gateway rechaza la publicación THEN el motivo en español y sigue en DRAFT."""
    fake_gateway.responses["publish_event"] = _error(estado, codigo)
    fake_gateway.responses["get_event"] = event_payload(status="DRAFT")
    resp = owner.post(PUBLISH)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == PAGE
    html = _html(owner.get(PAGE))
    assert texto in html and "Borrador" in html


def test_publicar_un_evento_ajeno_es_403(owner, fake_gateway):
    fake_gateway.responses["publish_event"] = _error(403, "FORBIDDEN_OWNERSHIP")
    assert owner.post(PUBLISH).status_code == 403


# --- Conversiones puras ---


@pytest.mark.parametrize(
    ("texto", "centavos"),
    [("15000", 1500000), ("15000,50", 1500050), ("15000.5", 1500050), ("0", 0), ("0,05", 5), ("19,99", 1999), ("0.07", 7),
     (" 8 ", 800), ("100.00", 10000), ("1234567", 123456700)],
)
def test_el_precio_se_convierte_a_centavos_sin_usar_float(texto, centavos):
    assert parse_price_cents(texto) == centavos


@pytest.mark.parametrize("texto", ["", " ", "abc", "-5", "1,234,5", "15.000", "1e3", "1,5,5", "10,555", ".5", "5.", "１２"])
def test_precios_invalidos(texto):
    with pytest.raises(OwnerFormError):
        parse_price_cents(texto)


def test_filas_con_espacios_lineas_vacias_y_minusculas():
    assert parse_rows(" a : 5 \n\nB:10\r\n") == [{"row_label": "a", "count": 5}, {"row_label": "B", "count": 10}]


@pytest.mark.parametrize("texto", ["", "\n \n", ":5", "A:", "A:5:6", "A 5", "A:-1", "A:5001", "A:0", "ABCDEFGHIJKLMNOPQ:5", "A:cinco"])
def test_filas_invalidas(texto):
    with pytest.raises(OwnerFormError):
        parse_rows(texto)


def test_participantes_con_dos_puntos_en_el_nombre():
    assert parse_participants("Orquesta: Sinfónica:Director\n\n Ana : Solista ") == [
        {"name": "Orquesta: Sinfónica", "role": "Director"}, {"name": "Ana", "role": "Solista"}]
    assert parse_participants("") == []


@pytest.mark.parametrize("texto", ["sin rol", ":rol", "nombre:", "a:b\nmal"])
def test_participantes_invalidos(texto):
    with pytest.raises(OwnerFormError):
        parse_participants(texto)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("2027-03-01T20:00", "2027-03-01T20:00:00Z"), ("2027-03-01T20:00:30", "2027-03-01T20:00:30Z")],
)
def test_las_fechas_se_envian_como_utc(texto, esperado):
    assert parse_utc_datetime(texto, "inicio") == esperado


@pytest.mark.parametrize("texto", ["", "ayer", "2027-13-01T20:00", "2027-03-01", "2027-03-01 20:00"])
def test_fechas_invalidas(texto):
    with pytest.raises(OwnerFormError, match="inicio"):
        parse_utc_datetime(texto, "inicio")


@pytest.mark.parametrize(("texto", "valor"), [("1", 1), ("500", 500), (" 20 ", 20)])
def test_capacidad_valida(texto, valor):
    assert parse_capacity(texto) == valor


@pytest.mark.parametrize("texto", ["", "0", "-1", "abc", "1.5", "99999999"])
def test_capacidad_invalida(texto):
    with pytest.raises(OwnerFormError):
        parse_capacity(texto)

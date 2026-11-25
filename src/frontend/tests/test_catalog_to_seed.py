"""Herramienta de demo que arma el mensaje de siembra de Ticketing desde un evento publicado (design, decisión 14)."""

import ast
import io
import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from scripts.catalog_to_seed import SeedError, build_message, main, make_gateway
from tests.purchase_support import EVENT_ID, SEAT_ID, SECTION_GEN, SECTION_NUM, event_payload, seats_payload
from web_app.errors import ApiError

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
OWNER_ID = "22222222-2222-4222-8222-222222222222"
SAMPLE = Path(__file__).resolve().parents[2] / "backend" / "ticketing" / "scripts" / "catalog_event_sample.json"
BACKEND_PACKAGES = {"gateway_app", "identity_app", "catalog_app", "ticketing_app", "payments_app"}


@pytest.fixture
def gateway(fake_gateway):
    fake_gateway.responses["get_event"] = event_payload()
    fake_gateway.responses["list_seats"] = seats_payload()
    return fake_gateway


def _run(argv, gateway=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, gateway=gateway, out=out, err=err, now=NOW)
    return code, out.getvalue(), err.getvalue()


# --- Contenido del mensaje ---


def test_el_mensaje_de_un_evento_mixto_tiene_el_formato_de_catalog_event_published(gateway):
    """GIVEN una sección numerada (filas A y B) y una general WHEN se arma el mensaje THEN tiene el formato esperado."""
    mensaje = build_message(gateway, EVENT_ID, now=NOW)
    assert mensaje["type"] == "catalog.event.published.v1" and mensaje["version"] == 1
    assert mensaje["occurred_at"] == "2026-11-25T12:00:00Z"
    assert uuid.UUID(mensaje["message_id"]) and uuid.UUID(mensaje["trace_id"])
    payload = mensaje["payload"]
    assert payload["event_id"] == EVENT_ID and payload["owner_id"] == OWNER_ID
    assert payload["currency"] == "ARS"
    assert payload["limits"] == {"max_seats_per_order": 6, "max_zone_qty_per_order": 8}
    assert payload["hold_ttl_seconds"] == 600


def test_las_secciones_conservan_ids_y_precios_de_catalog(gateway):
    numerada, general = build_message(gateway, EVENT_ID, now=NOW)["payload"]["sections"]
    assert (numerada["section_id"], numerada["type"], numerada["price_minor"]) == (SECTION_NUM, "NUMBERED", 1500000)
    assert (general["section_id"], general["type"], general["price_minor"], general["capacity"]) == (
        SECTION_GEN, "GENERAL", 500000, 500)
    assert "seats" not in general and "capacity" not in numerada


def test_los_asientos_llevan_seat_id_fila_y_numero_ordenados(gateway):
    gateway.responses["list_seats"] = list(reversed(seats_payload()))
    asientos = build_message(gateway, EVENT_ID, now=NOW)["payload"]["sections"][0]["seats"]
    assert [(a["row"], a["number"]) for a in asientos] == [("A", 1), ("A", 2), ("A", 3), ("B", 1), ("B", 2), ("B", 3)]
    assert asientos[0] == {"seat_id": SEAT_ID["A1"], "row": "A", "number": 1}


def test_las_filas_con_mas_de_una_letra_se_ordenan_despues_de_las_de_una_letra(gateway):
    gateway.responses["list_seats"] = [
        {"id": "a0000000-0000-4000-8000-0000000000aa", "section_id": SECTION_NUM, "row_label": "AA", "seat_number": 1, "coord_x": 1, "coord_y": 1},
        {"id": "a0000000-0000-4000-8000-0000000000bb", "section_id": SECTION_NUM, "row_label": "B", "seat_number": 1, "coord_x": 1, "coord_y": 1},
    ]
    filas = [a["row"] for a in build_message(gateway, EVENT_ID, now=NOW)["payload"]["sections"][0]["seats"]]
    assert filas == ["B", "AA"]


def test_solo_se_piden_los_asientos_de_las_secciones_numeradas(gateway):
    build_message(gateway, EVENT_ID, now=NOW)
    assert gateway.calls_to("list_seats") == [{"event_id": EVENT_ID, "section_id": SECTION_NUM}]


def test_el_message_id_es_estable_para_el_mismo_evento(gateway):
    primero = build_message(gateway, EVENT_ID, now=NOW)["message_id"]
    segundo = build_message(gateway, EVENT_ID, now=datetime(2027, 1, 1, tzinfo=UTC))["message_id"]
    assert primero == segundo


def test_el_mensaje_cumple_la_estructura_que_consume_seed_catalog(gateway):
    """Las claves que lee `catalog_seed_fake.seed_catalog_event` de Ticketing están todas presentes."""
    payload = build_message(gateway, EVENT_ID, now=NOW)["payload"]
    assert {"event_id", "currency", "sections"} <= set(payload)
    for seccion in payload["sections"]:
        assert {"section_id", "type", "price_minor"} <= set(seccion)
        if seccion["type"] == "NUMBERED":
            assert all({"seat_id", "row", "number"} <= set(a) for a in seccion["seats"])
        else:
            assert "capacity" in seccion


@pytest.mark.skipif(not SAMPLE.exists(), reason="el JSON de ejemplo de Ticketing no está en esta imagen")
def test_la_estructura_coincide_con_el_mensaje_de_ejemplo_de_ticketing(gateway):
    ejemplo = json.loads(SAMPLE.read_text(encoding="utf-8"))
    mensaje = build_message(gateway, EVENT_ID, now=NOW)
    assert set(mensaje) == set(ejemplo)
    assert set(mensaje["payload"]) == set(ejemplo["payload"])
    assert mensaje["payload"]["limits"] == ejemplo["payload"]["limits"]
    assert mensaje["payload"]["hold_ttl_seconds"] == ejemplo["payload"]["hold_ttl_seconds"]
    claves = {s["type"]: set(s) for s in mensaje["payload"]["sections"]}
    claves_ejemplo = {s["type"]: set(s) for s in ejemplo["payload"]["sections"]}
    assert claves == claves_ejemplo
    assert set(mensaje["payload"]["sections"][0]["seats"][0]) == set(ejemplo["payload"]["sections"][0]["seats"][0])


# --- Línea de comandos ---


def test_main_imprime_solo_el_json_en_stdout_y_termina_en_0(gateway):
    code, out, err = _run([EVENT_ID], gateway)
    assert code == 0 and err == ""
    impreso = json.loads(out)
    esperado = build_message(gateway, EVENT_ID, now=NOW)
    assert uuid.UUID(impreso.pop("trace_id")) and uuid.UUID(esperado.pop("trace_id"))  # el trace_id es aleatorio
    assert impreso == esperado
    assert out.endswith("\n") and out.count("\n") == 1  # una línea, lista para redirigir o canalizar


def test_un_evento_inexistente_termina_con_error_y_mensaje_claro(fake_gateway):
    """GIVEN un evento que no existe (404) WHEN se ejecuta THEN código distinto de cero y un mensaje claro en stderr."""
    fake_gateway.responses["get_event"] = ApiError(404, "EVENT_NOT_FOUND", "no existe", "r")
    code, out, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and out == ""
    assert "No se encontró" in err and EVENT_ID in err and "publicado" in err


def test_un_gateway_caido_termina_con_error_y_lo_dice(fake_gateway):
    fake_gateway.responses["get_event"] = ApiError(503, "UPSTREAM_UNAVAILABLE", "caído", "r")
    code, out, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and out == "" and "No se pudo conectar con el Gateway" in err


def test_otro_error_del_gateway_se_informa_con_su_codigo(fake_gateway):
    fake_gateway.responses["get_event"] = ApiError(500, "UNEXPECTED_RESPONSE", "raro", "r")
    code, _, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and "UNEXPECTED_RESPONSE" in err


@pytest.mark.parametrize("estado", ["DRAFT", "CANCELLED"])
def test_un_evento_no_publicado_no_se_siembra(fake_gateway, estado):
    fake_gateway.responses["get_event"] = event_payload(status=estado)
    code, out, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and out == "" and "no está publicado" in err and estado in err


def test_un_evento_sin_secciones_no_se_siembra(fake_gateway):
    fake_gateway.responses["get_event"] = event_payload(sections=[])
    code, out, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and out == "" and "no tiene secciones" in err


def test_una_seccion_numerada_sin_asientos_no_se_siembra(gateway):
    gateway.responses["list_seats"] = []
    code, out, err = _run([EVENT_ID], gateway)
    assert code == 1 and out == "" and "Platea Baja" in err and "sin asientos" in err


def test_monedas_mezcladas_no_se_pueden_sembrar(fake_gateway):
    evento = event_payload()
    evento["sections"][1]["currency"] = "USD"
    fake_gateway.responses["get_event"] = evento
    fake_gateway.responses["list_seats"] = seats_payload()
    code, out, err = _run([EVENT_ID], fake_gateway)
    assert code == 1 and out == "" and "moneda" in err and "ARS" in err and "USD" in err


@pytest.mark.parametrize("argv", [[], [EVENT_ID, "otro"], ["no-es-un-uuid"], ["../../x"]])
def test_un_uso_incorrecto_termina_en_2_sin_llamar_al_gateway(fake_gateway, argv):
    code, out, err = _run(argv, fake_gateway)
    assert code == 2 and out == "" and "Uso:" in err
    assert fake_gateway.calls == []


def test_buildmessage_levanta_seederror_con_el_motivo(fake_gateway):
    fake_gateway.responses["get_event"] = event_payload(sections=[])
    with pytest.raises(SeedError, match="no tiene secciones"):
        build_message(fake_gateway, EVENT_ID, now=NOW)


# --- Cliente real: solo rutas públicas, sin credenciales ---


def test_con_el_cliente_real_solo_lee_rutas_publicas_sin_credenciales():
    vistos = []

    def gateway(request: httpx.Request):
        vistos.append((request.method, request.url.path, request.headers.get("Authorization"), request.headers["X-Request-ID"]))
        if request.url.path.endswith("/seats"):
            return httpx.Response(200, json=seats_payload())
        return httpx.Response(200, json=event_payload())

    cliente = make_gateway({"GATEWAY_URL": "http://gateway.test", "GATEWAY_TIMEOUT_S": "3"}, transport=httpx.MockTransport(gateway))
    code, out, _ = _run([EVENT_ID], cliente)
    assert code == 0 and json.loads(out)["payload"]["event_id"] == EVENT_ID
    assert [(m, p) for m, p, _, _ in vistos] == [
        ("GET", f"/events/{EVENT_ID}"), ("GET", f"/events/{EVENT_ID}/sections/{SECTION_NUM}/seats")]
    assert all(auth is None for _, _, auth, _ in vistos)
    assert all(re.fullmatch(r"[A-Za-z0-9._-]{1,64}", rid) for _, _, _, rid in vistos)


def test_make_gateway_toma_la_url_y_el_timeout_del_entorno():
    cliente = make_gateway({"GATEWAY_URL": "http://gateway.interno:9000/", "GATEWAY_TIMEOUT_S": "4.5"})
    assert cliente.timeout_s == 4.5
    assert str(cliente._http.base_url).rstrip("/") == "http://gateway.interno:9000"


# --- Aislamiento del backend ---


def test_el_modulo_no_importa_nada_del_backend():
    """La herramienta habla con el Gateway por HTTP: no importa servicios ni el script de siembra de Ticketing."""
    fuente = Path(__file__).resolve().parents[1] / "scripts" / "catalog_to_seed.py"
    importados = set()
    for nodo in ast.walk(ast.parse(fuente.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            importados.update(a.name.split(".")[0] for a in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            importados.add(nodo.module.split(".")[0])
            if nodo.module.startswith("scripts"):
                importados.add(nodo.module)
    assert not importados & BACKEND_PACKAGES
    assert "scripts.seed_catalog" not in importados
    assert "sqlalchemy" not in importados and "asyncpg" not in importados

"""Páginas de error con request_id y la integración de la app con el cliente del Gateway (spec web-gateway-client)."""

import logging
import re
import time

import httpx
import pytest
from flask import abort

from web_app import create_app
from web_app.deps import get_gateway
from web_app.errors import ApiError
from web_app.gateway_client import HttpxGatewayClient
from web_app.session_store import Tokens


def _add_route(app, path, view):
    app.add_url_rule(path, endpoint=path.strip("/").replace("/", "_") or "root", view_func=view)


def _body(resp):
    return resp.get_data(as_text=True)


def test_gateway_caido_muestra_servicio_no_disponible_con_el_request_id(app, client):
    """GIVEN un Gateway que responde 503 UPSTREAM_UNAVAILABLE WHEN el usuario abre el listado THEN mensaje + request_id."""

    def view():
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", "Servicio interno no disponible.", "id-del-gateway")

    _add_route(app, "/_prueba/caido", view)
    resp = client.get("/_prueba/caido", headers={"X-Request-ID": "id-de-la-web"})
    assert resp.status_code == 503
    assert "no está disponible" in _body(resp)
    assert "id-de-la-web" in _body(resp)
    assert resp.headers["X-Request-ID"] == "id-de-la-web"


def test_timeout_del_gateway_tambien_es_una_pagina_503(app, client):
    def view():
        raise ApiError(504, "UPSTREAM_TIMEOUT", "lento", "r")

    _add_route(app, "/_prueba/timeout", view)
    resp = client.get("/_prueba/timeout")
    assert resp.status_code == 503
    assert "tardó demasiado" in _body(resp)


def test_error_de_negocio_conserva_su_estado_y_muestra_el_mensaje_en_espanol(app, client):
    def view():
        raise ApiError(404, "EVENT_NOT_FOUND", "no existe", "r")

    _add_route(app, "/_prueba/no-encontrado", view)
    resp = client.get("/_prueba/no-encontrado", headers={"X-Request-ID": "rid-404"})
    assert resp.status_code == 404
    assert "rid-404" in _body(resp)


def test_codigo_desconocido_muestra_mensaje_generico_original_y_request_id(app, client):
    def view():
        raise ApiError(409, "CODIGO_NUEVO", "detalle del backend", "r")

    _add_route(app, "/_prueba/desconocido", view)
    resp = client.get("/_prueba/desconocido", headers={"X-Request-ID": "rid-desconocido"})
    html = _body(resp)
    assert resp.status_code == 409
    assert "No pudimos completar la operación" in html
    assert "detalle del backend" in html
    assert "rid-desconocido" in html


def test_403_tiene_pagina_propia_con_request_id(app, client):
    _add_route(app, "/_prueba/prohibido", lambda: abort(403))
    resp = client.get("/_prueba/prohibido", headers={"X-Request-ID": "rid-403"})
    assert resp.status_code == 403
    assert "Acceso denegado" in _body(resp)
    assert "rid-403" in _body(resp)


def test_un_error_inesperado_no_expone_trazas(app, client, caplog):
    def view():
        raise RuntimeError("secreto-interno-xyz")

    _add_route(app, "/_prueba/explota", view)
    with caplog.at_level(logging.ERROR):
        resp = client.get("/_prueba/explota", headers={"X-Request-ID": "rid-500"})
    html = _body(resp)
    assert resp.status_code == 500
    assert "rid-500" in html
    assert "secreto-interno-xyz" not in html
    assert "Traceback" not in html
    assert any("secreto-interno-xyz" in r.getMessage() or r.exc_info for r in caplog.records)


def test_todas_las_paginas_de_error_conservan_la_marca(app, client):
    _add_route(app, "/_prueba/caido", lambda: (_ for _ in ()).throw(ApiError(503, "UPSTREAM_UNAVAILABLE", "m", "r")))
    for path in ("/_prueba/caido", "/no-existe"):
        html = _body(client.get(path))
        assert re.search(r"<title>[^<]*ByteTicket</title>", html)
        assert re.search(r"<header>.*ByteTicket.*</header>", html, re.DOTALL)


class _Sniffer:
    """Transporte que registra las llamadas y responde según `handler`."""

    def __init__(self, handler):
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request):
        self.requests.append(request)
        return self._handler(request)


def _app_with_real_client(base_settings, redis_client, handler):
    sniffer = _Sniffer(handler)
    app = create_app({**base_settings, "SESSION_REDIS": redis_client, "TESTING": True})
    # El cliente real, con transporte simulado, usando el mismo contexto de llamada que arma create_app.
    app.extensions["gateway"] = HttpxGatewayClient(
        "http://gateway.test", 10, app.extensions["call_context"], transport=httpx.MockTransport(sniffer)
    )
    return app, sniffer


def test_gateway_sin_respuesta_en_el_login_da_503_con_el_request_id_y_sin_reintentos(base_settings, redis_client):
    """GIVEN un Gateway que no responde WHEN se envía un login THEN página 503 con request_id y una sola llamada."""

    def timeout(request):
        raise httpx.ReadTimeout("sin respuesta")

    app, sniffer = _app_with_real_client(base_settings, redis_client, timeout)
    _add_route(app, "/_prueba/login", lambda: get_gateway().login("a@b.c", "clave-larga-123"))
    resp = app.test_client().get("/_prueba/login", headers={"X-Request-ID": "rid-login"})
    assert resp.status_code == 503
    assert "rid-login" in _body(resp)
    assert len(sniffer.requests) == 1
    assert sniffer.requests[0].headers["X-Request-ID"] == "rid-login"


def test_request_sin_id_previo_genera_uno_y_lo_envia_al_gateway(base_settings, redis_client):
    """GIVEN un request sin X-Request-ID WHEN la web llama a GET /events THEN el id generado viaja al Gateway."""
    app, sniffer = _app_with_real_client(base_settings, redis_client, lambda r: httpx.Response(200, json={"items": []}))
    _add_route(app, "/_prueba/listado", lambda: get_gateway().list_events())
    resp = app.test_client().get("/_prueba/listado")
    assert sniffer.requests[0].headers["X-Request-ID"] == resp.headers["X-Request-ID"]


@pytest.mark.parametrize(("con_sesion", "esperado"), [(True, "Bearer jwt-de-la-sesion"), (False, None)])
def test_el_token_sale_de_la_sesion_y_nunca_del_navegador(base_settings, redis_client, con_sesion, esperado):
    app, sniffer = _app_with_real_client(base_settings, redis_client, lambda r: httpx.Response(200, json={}))
    _add_route(app, "/_prueba/detalle", lambda: get_gateway().get_event("e1"))
    client = app.test_client()
    if con_sesion:
        with client.session_transaction() as sess:
            sess["role"] = "client"
            sid = sess.sid
        app.extensions["tokens"].store(sid, Tokens("jwt-de-la-sesion", "refresco", time.time() + 900))
    client.get("/_prueba/detalle", headers={"Authorization": "Bearer token-que-manda-el-navegador"})
    assert sniffer.requests[0].headers.get("Authorization") == esperado

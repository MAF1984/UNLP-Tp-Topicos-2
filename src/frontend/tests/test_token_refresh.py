"""Renovación del access token con lock por sesión (spec web-session-auth)."""

import threading
import time

import httpx
import pytest
from flask import jsonify

from web_app import create_app
from web_app.deps import get_gateway
from web_app.errors import ApiError
from web_app.gateway_client import HttpxGatewayClient
from web_app.session_store import SessionExpired, TokenManager, Tokens

SID = "sid-de-prueba"
NUEVO = {"access_token": "acceso-NUEVO", "refresh_token": "refresco-NUEVO", "token_type": "bearer", "expires_in": 900}


class _Reloj:
    def __init__(self, ahora=1_000_000.0):
        self.ahora = ahora

    def __call__(self):
        return self.ahora


class _GatewayLento:
    """Gateway cuyo refresh tarda, para que dos hilos se superpongan; cuenta las llamadas."""

    def __init__(self, demora=0.15, respuesta=NUEVO):
        self.llamadas = []
        self.demora = demora
        self.respuesta = respuesta

    def refresh(self, refresh_token):
        self.llamadas.append(refresh_token)
        time.sleep(self.demora)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


@pytest.fixture
def reloj():
    return _Reloj()


def _manager(redis_client, gateway, reloj):
    return TokenManager(redis_client, "byteticket:session:tokens:", 3600, lambda: gateway, clock=reloj)


def test_un_token_vigente_no_se_renueva(redis_client, reloj):
    gw = _GatewayLento()
    mgr = _manager(redis_client, gw, reloj)
    mgr.store(SID, Tokens("acceso-1", "refresco-1", reloj.ahora + 600))
    assert mgr.access_token(SID) == "acceso-1"
    assert gw.llamadas == []


def test_el_token_se_renueva_cuando_faltan_menos_de_30_segundos(redis_client, reloj):
    gw = _GatewayLento(demora=0)
    mgr = _manager(redis_client, gw, reloj)
    mgr.store(SID, Tokens("acceso-1", "refresco-1", reloj.ahora + 29))
    assert mgr.access_token(SID) == "acceso-NUEVO"
    assert gw.llamadas == ["refresco-1"]
    guardado = mgr.get(SID)
    assert (guardado.access_token, guardado.refresh_token) == ("acceso-NUEVO", "refresco-NUEVO")
    assert guardado.access_expires_at == reloj.ahora + 900


def test_sin_sesion_o_sin_tokens_no_hay_access_token(redis_client, reloj):
    mgr = _manager(redis_client, _GatewayLento(), reloj)
    assert mgr.access_token(SID) is None
    assert mgr.access_token(None) is None


def test_dos_hilos_con_el_token_por_vencer_producen_una_sola_rotacion(redis_client, reloj):
    """GIVEN el token por vencer WHEN dos hilos de la misma sesión lo piden THEN una sola llamada a refresh."""
    gw = _GatewayLento()
    mgr = _manager(redis_client, gw, reloj)
    mgr.store(SID, Tokens("acceso-1", "refresco-1", reloj.ahora + 5))
    resultados, largada = [], threading.Barrier(2)

    def pedir():
        largada.wait()
        resultados.append(mgr.access_token(SID))

    hilos = [threading.Thread(target=pedir) for _ in range(2)]
    [h.start() for h in hilos]
    [h.join(5) for h in hilos]
    assert gw.llamadas == ["refresco-1"]
    assert resultados == ["acceso-NUEVO", "acceso-NUEVO"]


def test_sesiones_distintas_no_se_bloquean_entre_si(redis_client, reloj):
    gw = _GatewayLento(demora=0.2)
    mgr = _manager(redis_client, gw, reloj)
    for sid in ("sid-a", "sid-b"):
        mgr.store(sid, Tokens("acceso-1", f"refresco-{sid}", reloj.ahora + 5))
    largada = threading.Barrier(2)
    inicio = time.monotonic()

    def pedir(sid):
        largada.wait()
        mgr.access_token(sid)

    hilos = [threading.Thread(target=pedir, args=(s,)) for s in ("sid-a", "sid-b")]
    [h.start() for h in hilos]
    [h.join(5) for h in hilos]
    assert sorted(gw.llamadas) == ["refresco-sid-a", "refresco-sid-b"]
    assert time.monotonic() - inicio < 0.35  # en paralelo, no una detrás de la otra


def test_un_refresh_rechazado_con_401_destruye_los_tokens_y_avisa(redis_client, reloj):
    gw = _GatewayLento(demora=0, respuesta=ApiError(401, "REFRESH_TOKEN_REUSED", "m", "r"))
    mgr = _manager(redis_client, gw, reloj)
    mgr.store(SID, Tokens("acceso-1", "refresco-1", reloj.ahora + 5))
    with pytest.raises(SessionExpired):
        mgr.access_token(SID)
    assert mgr.get(SID) is None


def test_un_fallo_transitorio_del_refresh_no_destruye_la_sesion(redis_client, reloj):
    gw = _GatewayLento(demora=0, respuesta=ApiError(503, "UPSTREAM_UNAVAILABLE", "m", "r"))
    mgr = _manager(redis_client, gw, reloj)
    mgr.store(SID, Tokens("acceso-1", "refresco-1", reloj.ahora + 5))
    with pytest.raises(ApiError):
        mgr.access_token(SID)
    assert mgr.get(SID) is not None


def test_los_tokens_expiran_con_la_sesion(redis_client, reloj):
    mgr = _manager(redis_client, _GatewayLento(), reloj)
    mgr.store(SID, Tokens("a", "r", reloj.ahora + 600))
    assert 0 < redis_client.ttl(f"byteticket:session:tokens:{SID}") <= 3600


# --- Integración con la app: requests concurrentes reales ---


def _app_con_gateway_real(base_settings, redis_client, handler):
    app = create_app({**base_settings, "SESSION_REDIS": redis_client, "TESTING": True})
    app.extensions["gateway"] = HttpxGatewayClient(
        "http://gateway.test", 10, app.extensions["call_context"], transport=httpx.MockTransport(handler)
    )
    app.add_url_rule("/_prueba/me", endpoint="prueba_me", view_func=lambda: jsonify(get_gateway().me()))
    return app


def _sesion_con_tokens(app, expira_en=5, access="acceso-VIEJO", refresh="refresco-VIEJO"):
    """Crea una sesión con tokens que vencen en `expira_en` segundos; devuelve su sid (el valor de la cookie)."""
    cliente = app.test_client()
    with cliente.session_transaction() as sess:
        sess["role"] = "client"
        sid = sess.sid
    app.extensions["tokens"].store(sid, Tokens(access, refresh, time.time() + expira_en))
    return sid


def test_dos_requests_simultaneos_de_la_misma_sesion_rotan_una_sola_vez(base_settings, redis_client):
    """GIVEN el access token vencido WHEN llegan dos requests simultáneos THEN el Gateway recibe un solo refresh."""
    vistos = {"refresh": [], "me": []}

    def gateway(request: httpx.Request):
        if request.url.path == "/auth/refresh":
            vistos["refresh"].append(request.content)
            time.sleep(0.15)
            return httpx.Response(200, json=NUEVO)
        vistos["me"].append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"role": "client"})

    app = _app_con_gateway_real(base_settings, redis_client, gateway)
    sid = _sesion_con_tokens(app)
    largada, estados = threading.Barrier(2), []

    def navegar():
        c = app.test_client()
        c.set_cookie("byteticket_session", sid)
        largada.wait()
        estados.append(c.get("/_prueba/me").status_code)

    hilos = [threading.Thread(target=navegar) for _ in range(2)]
    [h.start() for h in hilos]
    [h.join(5) for h in hilos]
    assert estados == [200, 200]
    assert len(vistos["refresh"]) == 1
    assert vistos["me"] == ["Bearer acceso-NUEVO", "Bearer acceso-NUEVO"]


def test_el_refresh_no_envia_el_access_token_vencido(base_settings, redis_client):
    capturados = []

    def gateway(request: httpx.Request):
        capturados.append((request.url.path, request.headers.get("Authorization")))
        if request.url.path == "/auth/refresh":
            return httpx.Response(200, json=NUEVO)
        return httpx.Response(200, json={})

    app = _app_con_gateway_real(base_settings, redis_client, gateway)
    sid = _sesion_con_tokens(app)
    c = app.test_client()
    c.set_cookie("byteticket_session", sid)
    c.get("/_prueba/me")
    assert capturados == [("/auth/refresh", None), ("/auth/me", "Bearer acceso-NUEVO")]


def test_un_request_lento_que_empezo_antes_no_pisa_los_tokens_renovados(base_settings, redis_client):
    """Un request que ya leyó la sesión y termina después del refresh no debe devolver los tokens viejos a Redis."""
    vistos = {"refresh": 0}
    inicio_lento, puede_terminar = threading.Event(), threading.Event()

    def gateway(request: httpx.Request):
        if request.url.path == "/auth/refresh":
            vistos["refresh"] += 1
            return httpx.Response(200, json=NUEVO)
        return httpx.Response(200, json={})

    app = _app_con_gateway_real(base_settings, redis_client, gateway)

    def lento():
        inicio_lento.set()
        assert puede_terminar.wait(5)
        return "terminado"

    app.add_url_rule("/_prueba/lento", endpoint="prueba_lento", view_func=lento)
    # El token tiene margen de sobra: el request lento no necesita renovar y arranca con la sesión ya leída.
    sid = _sesion_con_tokens(app, expira_en=600)

    resultado = {}

    def request_lento():
        c = app.test_client()
        c.set_cookie("byteticket_session", sid)
        resultado["lento"] = c.get("/_prueba/lento").status_code

    hilo = threading.Thread(target=request_lento)
    hilo.start()
    assert inicio_lento.wait(5)
    # Mientras el lento sigue en vuelo, otro request fuerza la renovación (el token pasa a estar por vencer).
    app.extensions["tokens"].store(sid, Tokens("acceso-VIEJO", "refresco-VIEJO", time.time() + 5))
    rapido = app.test_client()
    rapido.set_cookie("byteticket_session", sid)
    assert rapido.get("/_prueba/me").status_code == 200
    puede_terminar.set()
    hilo.join(5)

    assert resultado["lento"] == 200
    guardado = app.extensions["tokens"].get(sid)
    assert guardado.refresh_token == "refresco-NUEVO"
    assert vistos["refresh"] == 1


def test_si_el_refresh_es_rechazado_la_web_destruye_la_sesion_y_redirige_al_login(base_settings, redis_client):
    """GIVEN un refresh token rechazado con 401 WHEN la web intenta renovar THEN destruye la sesión e informa."""

    def gateway(request: httpx.Request):
        return httpx.Response(401, json={"error": {"code": "INVALID_REFRESH_TOKEN", "message": "m", "request_id": "r"}})

    app = _app_con_gateway_real(base_settings, redis_client, gateway)
    sid = _sesion_con_tokens(app)
    c = app.test_client()
    c.set_cookie("byteticket_session", sid)
    resp = c.get("/_prueba/me")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login")
    assert app.extensions["tokens"].get(sid) is None
    login = c.get("/login")
    assert "sesión expiró" in login.get_data(as_text=True)
    with c.session_transaction() as sess:
        assert "role" not in sess

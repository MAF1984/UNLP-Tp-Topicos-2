"""Cliente HTTP del API Gateway (spec web-gateway-client)."""

import json

import httpx
import pytest

from tests.fakes import FakeGateway
from web_app.errors import ApiError
from web_app.gateway_client import CallContext, HttpxGatewayClient
from web_app.ports import GatewayPort

BASE = "http://gateway.test"


def make_client(handler, *, token=None, request_id="req-1"):
    calls: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = HttpxGatewayClient(
        BASE, 10, lambda: CallContext(request_id, token), transport=httpx.MockTransport(recording)
    )
    return client, calls


def ok(body=None, status=200):
    return lambda request: httpx.Response(status, json=body if body is not None else {})


def test_el_puerto_es_abstracto_y_los_dos_adaptadores_lo_implementan():
    with pytest.raises(TypeError):
        GatewayPort()
    assert issubclass(HttpxGatewayClient, GatewayPort)
    assert isinstance(FakeGateway(), GatewayPort)


def test_envia_el_x_request_id_de_cada_llamada():
    """WHEN la web llama al Gateway THEN envía el X-Request-ID del request en curso."""
    client, calls = make_client(ok({"items": []}), request_id="abc-123")
    client.list_events()
    assert calls[0].headers["X-Request-ID"] == "abc-123"


def test_con_sesion_envia_authorization_tambien_en_rutas_publicas():
    """GIVEN un owner con sesión WHEN abre GET /events/{id} THEN la llamada lleva Authorization."""
    client, calls = make_client(ok({"id": "e1"}), token="jwt-del-owner")
    client.get_event("e1")
    client.list_events()
    assert [c.headers.get("Authorization") for c in calls] == ["Bearer jwt-del-owner"] * 2


def test_sin_sesion_no_envia_credenciales():
    client, calls = make_client(ok({"items": []}))
    client.list_events()
    assert "Authorization" not in calls[0].headers


@pytest.mark.parametrize(
    "operacion",
    [
        lambda c: c.login("a@b.c", "clave-larga-123"),
        lambda c: c.register("a@b.c", "clave-larga-123", "client"),
        lambda c: c.refresh("refresh-token"),
    ],
)
def test_login_registro_y_refresh_nunca_envian_authorization(operacion):
    """El refresh no debe enviar el access token vencido; login y registro tampoco llevan credenciales."""
    client, calls = make_client(ok({"access_token": "x"}, 200), token="jwt-vencido")
    operacion(client)
    assert "Authorization" not in calls[0].headers


def test_todas_las_llamadas_van_solo_al_gateway():
    """WHEN se recorren listado, detalle y compra THEN todos los destinos son el Gateway."""
    client, calls = make_client(ok({}, 200), token="t")
    client.list_events()
    client.get_event("e1")
    client.list_seats("e1", "s1")
    client.create_hold({"event_id": "e1"}, "k1")
    client.create_order("h1", "k2")
    client.get_order("o1")
    assert {c.url.host for c in calls} == {"gateway.test"}
    assert {c.url.scheme for c in calls} == {"http"}


def test_los_parametros_nulos_no_se_envian():
    client, calls = make_client(ok({"items": []}))
    client.list_events(page=2, page_size=20, category=None, city="La Plata")
    assert dict(calls[0].url.params) == {"page": "2", "page_size": "20", "city": "La Plata"}


def test_los_ids_del_path_se_codifican():
    """Un id con caracteres de path no puede salirse de la ruta prevista."""
    client, calls = make_client(ok({}))
    client.get_event("../admin/ping")
    assert calls[0].url.raw_path == b"/events/..%2Fadmin%2Fping"


def test_envia_idempotency_key_e_if_match_como_headers():
    client, calls = make_client(ok({"hold_id": "h"}, 201), token="t")
    client.create_hold({"event_id": "e1", "seat_ids": ["s1"]}, "clave-hold")
    client.create_order("h1", "clave-orden")
    client.release_hold("h1", 3, "clave-liberar")
    assert calls[0].headers["Idempotency-Key"] == "clave-hold"
    assert json.loads(calls[0].content) == {"event_id": "e1", "seat_ids": ["s1"]}
    assert calls[1].headers["Idempotency-Key"] == "clave-orden"
    assert json.loads(calls[1].content) == {"hold_id": "h1"}
    assert calls[2].method == "DELETE"
    assert calls[2].headers["If-Match"] == "3"
    assert calls[2].headers["Idempotency-Key"] == "clave-liberar"


def test_liberar_sin_idempotency_key_no_la_envia():
    client, calls = make_client(ok({}), token="t")
    client.release_hold("h1", 1)
    assert "Idempotency-Key" not in calls[0].headers


def test_logout_envia_el_refresh_token_y_acepta_204():
    client, calls = make_client(lambda r: httpx.Response(204), token="t")
    assert client.logout("refresh-1") is None
    assert json.loads(calls[0].content) == {"refresh_token": "refresh-1"}
    assert calls[0].headers["Authorization"] == "Bearer t"


def test_devuelve_el_json_de_las_respuestas_exitosas():
    client, _ = make_client(ok({"order_id": "o1", "status": "PAID"}, 200), token="t")
    assert client.get_order("o1") == {"order_id": "o1", "status": "PAID"}


def test_error_con_formato_plano_levanta_api_error():
    client, _ = make_client(
        lambda r: httpx.Response(
            409, json={"code": "SEAT_UNAVAILABLE", "message": "m", "request_id": "r9"}, headers={"Retry-After": "3"}
        ),
        token="t",
    )
    with pytest.raises(ApiError) as info:
        client.create_hold({"event_id": "e1"}, "k")
    assert (info.value.status, info.value.code, info.value.request_id, info.value.retry_after) == (
        409,
        "SEAT_UNAVAILABLE",
        "r9",
        3,
    )


def test_respuesta_exitosa_que_no_es_json_es_un_error_inesperado():
    client, _ = make_client(lambda r: httpx.Response(200, text="<html>proxy</html>"))
    with pytest.raises(ApiError) as info:
        client.list_events()
    assert info.value.code == "UNEXPECTED_RESPONSE"


def test_timeout_no_se_reintenta_en_operaciones_que_modifican_estado():
    """GIVEN un Gateway sin respuesta WHEN se envía el login THEN falla una vez y no se reintenta."""

    def handler(request):
        raise httpx.ReadTimeout("sin respuesta")

    client, calls = make_client(handler, request_id="mi-id")
    with pytest.raises(ApiError) as info:
        client.login("a@b.c", "clave-larga-123")
    assert (info.value.status, info.value.code, info.value.request_id) == (504, "UPSTREAM_TIMEOUT", "mi-id")
    assert len(calls) == 1


def test_error_de_conexion_no_se_reintenta_en_un_post():
    def handler(request):
        raise httpx.ConnectError("rechazada")

    client, calls = make_client(handler)
    with pytest.raises(ApiError) as info:
        client.create_order("h1", "k")
    assert (info.value.status, info.value.code) == (503, "UPSTREAM_UNAVAILABLE")
    assert len(calls) == 1


def test_el_timeout_configurado_llega_al_cliente_http():
    client = HttpxGatewayClient(BASE, 7.5, lambda: CallContext("r"), transport=httpx.MockTransport(ok({})))
    assert client.timeout_s == 7.5


def test_operaciones_administrativas_envian_rutas_payload_y_authorization():
    client, calls = make_client(ok({"status": "ok"}), token="jwt-admin", request_id="rid-adm")
    client.approve_refund("ref-1", note="verificado")
    client.approve_refund("ref-2")
    client.reject_refund("ref-3", reason="fuera de política")
    client.update_user_role("usr-1", "event_owner")
    client.update_user_status("usr-2", is_active=False)

    assert calls[0].method == "POST"
    assert calls[0].url.path == "/refunds/ref-1/approve"
    assert json.loads(calls[0].content) == {"note": "verificado"}
    assert calls[0].headers["Authorization"] == "Bearer jwt-admin"
    assert calls[0].headers["X-Request-ID"] == "rid-adm"

    assert calls[1].method == "POST"
    assert calls[1].url.path == "/refunds/ref-2/approve"
    assert json.loads(calls[1].content) == {}

    assert calls[2].method == "POST"
    assert calls[2].url.path == "/refunds/ref-3/reject"
    assert json.loads(calls[2].content) == {"reason": "fuera de política"}

    assert calls[3].method == "PATCH"
    assert calls[3].url.path == "/admin/users/usr-1/role"
    assert json.loads(calls[3].content) == {"role": "event_owner"}

    assert calls[4].method == "PATCH"
    assert calls[4].url.path == "/admin/users/usr-2/status"
    assert json.loads(calls[4].content) == {"is_active": False}


def test_operaciones_web_v2_busqueda_disponibilidad_ordenes_usuarios_y_cola():
    client, calls = make_client(ok({"items": [], "status": "WAITING"}), token="jwt-cli", request_id="rid-v2")
    client.list_admin_users(q="demo", role="client", page=2, page_size=10)
    client.search_events(
        q="jazz", category="Música", city="La Plata", date_from="2026-12-01T00:00:00Z", date_to=None, sort="date", page=2
    )
    client.get_availability("ev-1", include_seats=True)
    client.list_orders(page=2, page_size=15)
    client.join_waiting_room("ev-1")
    client.get_waiting_room_position("ev-1")
    client.leave_waiting_room("ev-1")
    client.create_hold({"event_id": "ev-1"}, "idem-1", admission_token="adm-jwt-123")

    assert calls[0].method == "GET" and calls[0].url.path == "/admin/users"
    assert dict(calls[0].url.params) == {"q": "demo", "role": "client", "page": "2", "page_size": "10"}

    assert calls[1].method == "GET" and calls[1].url.path == "/events/search"
    assert dict(calls[1].url.params) == {
        "q": "jazz",
        "category": "Música",
        "city": "La Plata",
        "from": "2026-12-01T00:00:00Z",
        "sort": "date",
        "page": "2",
        "page_size": "20",
    }

    assert calls[2].method == "GET" and calls[2].url.path == "/events/ev-1/availability"
    assert dict(calls[2].url.params) == {"include": "seats"}

    assert calls[3].method == "GET" and calls[3].url.path == "/orders"
    assert dict(calls[3].url.params) == {"page": "2", "page_size": "15"}

    assert calls[4].method == "POST" and calls[4].url.path == "/waiting-room/events/ev-1/join"
    assert calls[5].method == "GET" and calls[5].url.path == "/waiting-room/events/ev-1/position"
    assert calls[6].method == "DELETE" and calls[6].url.path == "/waiting-room/events/ev-1/position"

    assert calls[7].method == "POST" and calls[7].url.path == "/holds"
    assert calls[7].headers["Idempotency-Key"] == "idem-1"
    assert calls[7].headers["X-Admission-Token"] == "adm-jwt-123"

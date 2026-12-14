"""Seguimiento del pago, resultados por estado y "Mis tickets" (spec web-ticket-purchase)."""

import re
from urllib.parse import urlsplit

import pytest

from tests.purchase_support import (
    EVENT_ID,
    ORDER_ID,
    SEAT_ID,
    SECTION_GEN,
    TITLE,
    order_payload,
    put_order_record,
)
from web_app.errors import ApiError

STATUS_URL = f"/orders/{ORDER_ID}/status"
FINALES = ["PAID", "FAILED", "EXPIRED", "FAILED_LATE_PAYMENT"]


def _html(resp):
    return resp.get_data(as_text=True)


def _tickets():
    return [
        {"ticket_id": "t1", "seat_id": SEAT_ID["A1"], "zone_id": None, "status": "ISSUED"},
        {"ticket_id": "t2", "seat_id": SEAT_ID["B2"], "zone_id": None, "status": "ISSUED"},
        {"ticket_id": "t3", "seat_id": None, "zone_id": SECTION_GEN, "status": "ISSUED"},
    ]


@pytest.fixture
def cliente(client, sign_in):
    sign_in(client, role="client")
    put_order_record(client)
    return client


# --- Página de la orden y fragmento de seguimiento ---


def test_la_pagina_de_la_orden_incluye_el_fragmento_con_polling(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = order_payload("PENDING_PAYMENT")
    html = _html(cliente.get(f"/orders/{ORDER_ID}"))
    assert "pago en proceso" in html.lower()
    assert f'hx-get="{STATUS_URL}"' in html and 'hx-trigger="every 2s"' in html


def test_fragmento_pendiente_sigue_consultando_cada_2_segundos(cliente, fake_gateway):
    """GIVEN una orden en PENDING_PAYMENT WHEN la web consulta su estado THEN 'pago en proceso' y vuelve a consultar."""
    fake_gateway.responses["get_order"] = order_payload("PENDING_PAYMENT")
    html = _html(cliente.get(STATUS_URL))
    assert "pago en proceso" in html.lower()
    assert 'hx-trigger="every 2s"' in html and f'hx-get="{STATUS_URL}"' in html
    assert 'hx-swap="outerHTML"' in html
    assert fake_gateway.calls_to("get_order") == [{"order_id": ORDER_ID}]


def test_pago_aprobado_muestra_los_tickets_con_su_etiqueta_y_deja_de_consultar(cliente, fake_gateway):
    """GIVEN el estado PAID con tickets WHEN la web consulta THEN deja de consultar y muestra los tickets."""
    fake_gateway.responses["get_order"] = order_payload("PAID", tickets=_tickets())
    html = _html(cliente.get(STATUS_URL))
    assert "hx-trigger" not in html
    assert "Compra confirmada" in html
    assert "Platea Baja, fila A, asiento 1" in html and "Platea Baja, fila B, asiento 2" in html
    assert "Campo (sin asiento fijo)" in html
    assert "45.000,00 ARS" in html
    assert 'href="/tickets"' in html


def test_pago_rechazado_informa_el_motivo_y_que_los_lugares_se_liberaron(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = order_payload("FAILED", failure_reason="PAYMENT_FAILED")
    html = _html(cliente.get(STATUS_URL))
    assert "hx-trigger" not in html
    assert "pago fue rechazado" in html and "lugares fueron liberados" in html


def test_falla_sin_motivo_conocido_tiene_mensaje_generico(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = order_payload("FAILED", failure_reason="OTRO_MOTIVO")
    html = _html(cliente.get(STATUS_URL))
    assert "no se pudo completar" in html and "lugares fueron liberados" in html


def test_orden_vencida_informa_que_el_tiempo_de_la_reserva_vencio(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = order_payload("EXPIRED")
    html = _html(cliente.get(STATUS_URL))
    assert "hx-trigger" not in html
    assert "tiempo de la reserva venció" in html


def test_pago_tardio_sin_lugar_informa_el_reembolso(cliente, fake_gateway):
    """GIVEN FAILED_LATE_PAYMENT WHEN la web la muestra THEN dice que el lugar ya no estaba disponible y el reembolso."""
    fake_gateway.responses["get_order"] = order_payload("FAILED_LATE_PAYMENT")
    html = _html(cliente.get(STATUS_URL))
    assert "hx-trigger" not in html
    assert "lugar ya no estaba disponible" in html and "reembolso" in html


def test_un_estado_desconocido_no_rompe_la_pagina(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = order_payload("ESTADO_NUEVO")
    resp = cliente.get(STATUS_URL)
    assert resp.status_code == 200 and "ESTADO_NUEVO" in _html(resp)
    assert "hx-trigger" not in _html(resp)


@pytest.mark.parametrize("estado", FINALES)
def test_los_estados_finales_nunca_incluyen_el_trigger(cliente, fake_gateway, estado):
    fake_gateway.responses["get_order"] = order_payload(estado, tickets=_tickets() if estado == "PAID" else [])
    assert "hx-trigger" not in _html(cliente.get(STATUS_URL))


# --- Tiempo máximo de seguimiento ---


def test_pasados_60_segundos_deja_de_consultar_y_ofrece_actualizar(client, sign_in, fake_gateway):
    """GIVEN una orden pendiente tras 60 s WHEN vence el tiempo de seguimiento THEN botón Actualizar sin polling."""
    sign_in(client, role="client")
    put_order_record(client, created_ago=61)
    fake_gateway.responses["get_order"] = order_payload("PENDING_PAYMENT")
    html = _html(client.get(STATUS_URL))
    assert "hx-trigger" not in html
    assert "sigue en proceso" in html
    assert re.search(rf'<button[^>]*hx-get="{STATUS_URL}"[^>]*>\s*Actualizar', html)


def test_justo_antes_de_los_60_segundos_todavia_consulta(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    put_order_record(client, created_ago=55)
    fake_gateway.responses["get_order"] = order_payload("PENDING_PAYMENT")
    assert 'hx-trigger="every 2s"' in _html(client.get(STATUS_URL))


def test_una_orden_que_no_esta_en_la_sesion_no_hace_polling_automatico(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    fake_gateway.responses["get_order"] = order_payload("PENDING_PAYMENT")
    html = _html(client.get(STATUS_URL))
    assert "hx-trigger" not in html and "Actualizar" in html


# --- Errores durante el seguimiento ---


@pytest.mark.parametrize("error", [ApiError(503, "UPSTREAM_UNAVAILABLE", "m", "r"), ApiError(404, "ORDER_NOT_FOUND", "m", "r")])
def test_un_error_al_consultar_devuelve_un_fragmento_200_con_reintento(cliente, fake_gateway, error):
    """HTMX no reemplaza respuestas 4xx/5xx: el fragmento de error se responde con 200 y un botón para reintentar."""
    fake_gateway.responses["get_order"] = error
    resp = cliente.get(STATUS_URL)
    assert resp.status_code == 200
    assert "No pudimos consultar" in _html(resp)
    assert "Reintentar" in _html(resp) and "hx-trigger" not in _html(resp)


def test_un_401_durante_el_seguimiento_lleva_al_login(cliente, fake_gateway):
    fake_gateway.responses["get_order"] = ApiError(401, "UNAUTHENTICATED", "m", "r")
    resp = cliente.get(STATUS_URL)
    assert resp.status_code == 302 and urlsplit(resp.headers["Location"]).path == "/login"


def test_ordenes_ajenas_o_sin_sesion_no_se_consultan(client, fake_gateway, sign_in):
    assert client.get(STATUS_URL).status_code == 302
    sign_in(client, role="event_owner")
    assert client.get(STATUS_URL).status_code == 403
    assert fake_gateway.calls == []


def test_un_id_de_orden_con_formato_invalido_es_404_sin_llamar_al_gateway(cliente, fake_gateway):
    assert cliente.get("/orders/no-es-un-uuid/status").status_code == 404
    assert cliente.get("/orders/no-es-un-uuid").status_code == 404
    assert fake_gateway.calls == []


# --- Mis tickets ---


def test_mis_tickets_muestra_etiquetas_de_asiento_y_de_zona(cliente, fake_gateway):
    """GIVEN una orden PAID en la sesión WHEN abre 'Mis tickets' THEN evento y etiquetas legibles."""
    fake_gateway.responses["get_order"] = order_payload("PAID", tickets=_tickets())
    html = _html(cliente.get("/tickets"))
    assert TITLE in html
    assert "Platea Baja, fila A, asiento 1" in html
    assert "Platea Baja, fila B, asiento 2" in html
    assert "Campo (sin asiento fijo)" in html
    assert f'href="/events/{EVENT_ID}"' in html


def test_mis_tickets_omite_las_ordenes_que_no_estan_pagadas(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    put_order_record(client, order_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    put_order_record(client, order_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    fake_gateway.responses["get_order"] = lambda order_id: (
        order_payload("PAID", order_id=order_id, tickets=_tickets()[:1])
        if order_id.startswith("aaaa") else order_payload("FAILED", order_id=order_id))
    html = _html(client.get("/tickets"))
    assert html.count("Platea Baja, fila A, asiento 1") == 1


def test_sesion_nueva_sin_ordenes_muestra_estado_vacio_con_enlace_al_catalogo(client, sign_in, fake_gateway):
    """GIVEN una cuenta sin órdenes WHEN abre 'Mis tickets' THEN muestra estado vacío con enlace al catálogo."""
    sign_in(client, role="client")
    fake_gateway.responses["list_orders"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    html = _html(client.get("/tickets"))
    assert "todavía no tenés" in html.lower() or "todavía no hay compras" in html.lower()
    assert 'href="/"' in html


def test_mis_tickets_persisten_en_nueva_sesion_via_get_orders_sin_qr(client, sign_in, fake_gateway):
    """GIVEN una sesión nueva (sin órdenes en sesión) WHEN GET /orders trae órdenes PAID THEN se muestran con título."""
    sign_in(client, role="client")
    fake_gateway.responses["list_orders"] = {
        "items": [
            {
                "order_id": ORDER_ID,
                "hold_id": "22222222-2222-4222-8222-222222222222",
                "event_id": EVENT_ID,
                "status": "PAID",
                "total_minor": 3500000,
                "currency": "ARS",
                "created_at": "2026-12-13T18:00:00Z",
                "version": 1,
            }
        ],
        "total": 1,
        "page": 1,
        "page_size": 20,
    }
    fake_gateway.responses["get_order"] = {**order_payload("PAID", tickets=_tickets()[:1]), "total_minor": 3500000}
    fake_gateway.responses["get_event"] = {"id": EVENT_ID, "title": "Recital Persistente"}
    resp = client.get("/tickets")
    assert resp.status_code == 200
    html = _html(resp)
    assert "Recital Persistente" in html
    assert "35.000,00 ARS" in html
    assert "Solicitar devolución" in html
    assert "<svg" not in html.lower()


def test_un_error_en_una_orden_no_rompe_la_pagina_de_tickets(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    put_order_record(client, order_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    put_order_record(client, order_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")

    def respuesta(order_id):
        if order_id.startswith("aaaa"):
            raise ApiError(503, "UPSTREAM_UNAVAILABLE", "m", "r")
        return order_payload("PAID", order_id=order_id, tickets=_tickets()[:1])

    fake_gateway.responses["get_order"] = respuesta
    resp = client.get("/tickets")
    assert resp.status_code == 200
    assert "Platea Baja, fila A, asiento 1" in _html(resp)
    assert "No pudimos consultar" in _html(resp)


def test_mis_tickets_consulta_como_maximo_las_20_ordenes_mas_recientes(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    for n in range(25):
        put_order_record(client, order_id=f"{n:08d}-0000-4000-8000-000000000000", created_ago=1000 - n)
    fake_gateway.responses["get_order"] = lambda order_id: order_payload("FAILED", order_id=order_id)
    client.get("/tickets")
    consultadas = [c["order_id"] for c in fake_gateway.calls_to("get_order")]
    assert len(consultadas) == 20
    assert "00000024-0000-4000-8000-000000000000" in consultadas and "00000000-0000-4000-8000-000000000000" not in consultadas


def test_mis_tickets_exige_sesion_de_cliente(client, sign_in, fake_gateway):
    assert client.get("/tickets").status_code == 302
    sign_in(client, role="event_owner")
    assert client.get("/tickets").status_code == 403

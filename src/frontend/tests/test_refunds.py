"""Pruebas de solicitud y visualización de devoluciones en ByteTicket Web (11-refunds-saga, ADR 008 rev. 2)."""

import json
import uuid

import httpx
import pytest

from tests.purchase_support import ORDER_ID, SEAT_ID, order_payload, put_order_record
from web_app.errors import ApiError
from web_app.gateway_client import CallContext, HttpxGatewayClient


def test_httpx_gateway_client_envia_create_refund_y_list_refunds_con_headers():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"refund_id": "ref-1", "status": "REQUESTED"})
        return httpx.Response(200, json={"items": [], "total": 0, "page": 1, "page_size": 20})

    ctx = CallContext(
        request_id="req-123",
        access_token="jwt-abc",
        traceparent="00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
    )
    gw = HttpxGatewayClient("http://gw.test", 5.0, lambda: ctx, transport=httpx.MockTransport(handler))
    try:
        key = str(uuid.uuid4())
        created = gw.create_refund(ORDER_ID, "No puedo ir", key)
        listed = gw.list_refunds(status="REQUESTED", page=2, page_size=10)
    finally:
        gw.close()

    assert created["refund_id"] == "ref-1"
    assert listed["total"] == 0
    post_req, get_req = seen
    assert (post_req.method, post_req.url.path) == ("POST", "/refunds")
    assert post_req.headers["Idempotency-Key"] == key
    assert post_req.headers["Authorization"] == "Bearer jwt-abc"
    assert post_req.headers["X-Request-ID"] == "req-123"
    assert post_req.headers["traceparent"] == ctx.traceparent
    assert json.loads(post_req.content) == {"order_id": ORDER_ID, "reason": "No puedo ir"}
    assert (get_req.method, get_req.url.path, str(get_req.url.query, "utf-8")) == (
        "GET",
        "/refunds",
        "status=REQUESTED&page=2&page_size=10",
    )


def test_mis_tickets_muestra_boton_solicitar_devolucion_y_envia_con_idempotency_key(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    put_order_record(client, order_id=ORDER_ID)
    fake_gateway.responses["get_order"] = order_payload(
        status="PAID",
        tickets=[{"ticket_id": "t1", "seat_id": SEAT_ID["A1"], "status": "ISSUED"}],
    )
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 50}
    fake_gateway.responses["create_refund"] = {"refund_id": "r-1", "order_id": ORDER_ID, "status": "REQUESTED"}

    page = client.get("/tickets")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Solicitar devolución" in html
    assert f"/orders/{ORDER_ID}/refund" in html

    idem = str(uuid.uuid4())
    resp = client.post(
        f"/orders/{ORDER_ID}/refund",
        data={"reason": "Cambio de fecha", "idempotency_key": idem},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Solicitud de devolución enviada" in resp.get_data(as_text=True)
    calls = fake_gateway.calls_to("create_refund")
    assert calls == [{"order_id": ORDER_ID, "reason": "Cambio de fecha", "idempotency_key": idem}]


@pytest.mark.parametrize(
    ("order_status", "refund_status", "expected_label", "can_request"),
    [
        ("PAID", "REQUESTED", "Devolución pendiente de aprobación", False),
        ("PAID", "REFUND_IN_PROGRESS", "Devolución en curso", False),
        ("REFUNDED", "COMPLETED", "Devolución completada", False),
        ("PAID", "REJECTED", "Devolución rechazada", True),
        ("PAID", "FAILED", "Devolución fallida", True),
    ],
)
def test_mis_tickets_muestra_estado_de_devolucion_y_habilita_resolicitud_solo_si_corresponde(
    client, sign_in, fake_gateway, order_status, refund_status, expected_label, can_request
):
    sign_in(client, role="client")
    put_order_record(client, order_id=ORDER_ID)
    fake_gateway.responses["get_order"] = order_payload(
        status=order_status,
        tickets=[{"ticket_id": "t1", "seat_id": SEAT_ID["A1"], "status": "ISSUED"}],
    )
    fake_gateway.responses["list_refunds"] = {
        "items": [
            {
                "refund_id": "r-1",
                "order_id": ORDER_ID,
                "status": refund_status,
                "decision_note": "Motivo admin" if refund_status == "REJECTED" else None,
            }
        ],
        "total": 1,
        "page": 1,
        "page_size": 50,
    }

    page = client.get("/tickets")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert expected_label in html
    assert f'data-refund-status="{refund_status}"' in html
    assert ("Solicitar devolución" in html) is can_request
    if refund_status == "REJECTED":
        assert "Motivo admin" in html


def test_solicitar_devolucion_muestra_error_amigable_si_ventana_cerrada(client, sign_in, fake_gateway):
    sign_in(client, role="client")
    put_order_record(client, order_id=ORDER_ID)
    fake_gateway.responses["get_order"] = order_payload(status="PAID", tickets=[])
    fake_gateway.responses["create_refund"] = ApiError(409, "REFUND_WINDOW_CLOSED", "Fuera de plazo", "req-9")

    resp = client.post(
        f"/orders/{ORDER_ID}/refund",
        data={"reason": "Tarde", "idempotency_key": str(uuid.uuid4())},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "48 h antes del evento" in resp.get_data(as_text=True)

"""Sala de espera virtual en ByteTicket Web (spec web-waiting-room)."""

from urllib.parse import parse_qs, urlsplit

from flask.testing import FlaskClient

from web_app.errors import ApiError

EVENT_ID = "11111111-1111-4111-8111-111111111111"
SECTION_NUM = "22222222-2222-4222-8222-222222222222"
SEAT_ID = "33333333-3333-4333-8333-333333333333"
ADMISSION_TOKEN = "eyJ.token-admision-secreto.firma"


def _html(resp) -> str:
    return resp.get_data(as_text=True)


def _queue_event():
    return {
        "id": EVENT_ID,
        "title": "Show Masivo",
        "description": "Evento de alta demanda",
        "category": "Música",
        "status": "PUBLISHED",
        "requires_queue": True,
        "starts_at": "2026-12-20T21:00:00Z",
        "ends_at": "2026-12-20T23:59:00Z",
        "venue": {"name": "Estadio Único", "address": "Av. 25", "city": "La Plata"},
        "participants": [],
        "sections": [
            {
                "id": SECTION_NUM,
                "event_id": EVENT_ID,
                "name": "Platea",
                "section_type": "NUMBERED",
                "price_cents": 1500000,
                "currency": "ARS",
                "capacity": 10,
                "max_per_order": 4,
            }
        ],
    }


def test_visitante_anonimo_y_otros_roles_no_pueden_entrar_a_sala_de_espera(client, fake_gateway, sign_in):
    r_anon = client.get(f"/events/{EVENT_ID}/waiting-room")
    assert r_anon.status_code == 302
    assert urlsplit(r_anon.headers["Location"]).path == "/login"
    assert parse_qs(urlsplit(r_anon.headers["Location"]).query) == {"next": [f"/events/{EVENT_ID}/waiting-room"]}

    for role in ("event_owner", "admin"):
        sign_in(client, role=role)
        assert client.get(f"/events/{EVENT_ID}/waiting-room").status_code == 403
    assert fake_gateway.calls == []


def test_cliente_entra_en_cola_y_ve_posicion_y_polling_htmx(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    fake_gateway.responses["get_event"] = _queue_event()
    fake_gateway.responses["join_waiting_room"] = {
        "status": "WAITING",
        "position": 12,
        "ahead": 11,
        "poll_after_ms": 3000,
    }
    resp = client.get(f"/events/{EVENT_ID}/waiting-room")
    assert resp.status_code == 200
    html = _html(resp)
    assert "Show Masivo" in html
    assert "12" in html
    assert "11" in html
    assert f'hx-get="/events/{EVENT_ID}/waiting-room/status"' in html
    assert "every 3000ms" in html


def test_evento_sin_cola_409_redirige_al_detalle(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    fake_gateway.responses["join_waiting_room"] = ApiError(409, "QUEUE_NOT_REQUIRED", "no queue", "rid-nq")
    resp = client.get(f"/events/{EVENT_ID}/waiting-room")
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"/events/{EVENT_ID}"


def test_admision_guarda_token_solo_en_sesion_de_servidor_y_no_lo_expone_en_html(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    fake_gateway.responses["get_waiting_room_position"] = {
        "status": "ADMITTED",
        "admission_token": ADMISSION_TOKEN,
        "expires_at": "2026-12-20T21:10:00Z",
    }
    resp = client.get(f"/events/{EVENT_ID}/waiting-room/status")
    assert resp.status_code == 200
    html = _html(resp)
    assert ADMISSION_TOKEN not in html
    assert ADMISSION_TOKEN not in str(dict(resp.headers))
    assert "hx-trigger" not in html
    assert f'/events/{EVENT_ID}' in html
    with client.session_transaction() as sess:
        assert sess["admission_tokens"][EVENT_ID]["token"] == ADMISSION_TOKEN


def test_salir_de_la_cola_requiere_csrf_limpia_token_y_llama_delete(app, client, fake_gateway, sign_in):
    raw = FlaskClient(app, app.response_class, use_cookies=True)
    sign_in(raw, role="client")
    assert raw.post(f"/events/{EVENT_ID}/waiting-room/leave").status_code == 403

    sign_in(client, role="client")
    with client.session_transaction() as sess:
        sess["admission_tokens"] = {EVENT_ID: {"token": ADMISSION_TOKEN, "expires_at": "2026-12-20T21:10:00Z"}}
    fake_gateway.responses["leave_waiting_room"] = None
    resp = client.post(f"/events/{EVENT_ID}/waiting-room/leave")
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"/events/{EVENT_ID}"
    assert fake_gateway.calls_to("leave_waiting_room") == [{"event_id": EVENT_ID}]
    with client.session_transaction() as sess:
        assert EVENT_ID not in sess.get("admission_tokens", {})


def test_cola_no_disponible_503_muestra_aviso_con_request_id(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    fake_gateway.responses["join_waiting_room"] = ApiError(503, "QUEUE_UNAVAILABLE", "redis down", "rid-q503")
    resp = client.get(f"/events/{EVENT_ID}/waiting-room", headers={"X-Request-ID": "rid-q503"})
    assert resp.status_code == 503
    html = _html(resp)
    assert "sala de espera" in html.lower()
    assert "rid-q503" in html


def test_create_hold_envia_admission_token_desde_sesion(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    with client.session_transaction() as sess:
        sess["admission_tokens"] = {EVENT_ID: {"token": ADMISSION_TOKEN, "expires_at": "2026-12-20T21:10:00Z"}}
    fake_gateway.responses["get_event"] = _queue_event()
    fake_gateway.responses["list_seats"] = [
        {"id": SEAT_ID, "section_id": SECTION_NUM, "row_label": "A", "seat_number": 1}
    ]
    fake_gateway.responses["create_hold"] = {
        "hold_id": "44444444-4444-4444-8444-444444444444",
        "version": 1,
        "held_until": "2026-12-20T21:10:00Z",
    }
    resp = client.post(f"/events/{EVENT_ID}/hold", data={"seat": SEAT_ID})
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/hold"
    calls = fake_gateway.calls_to("create_hold")
    assert len(calls) == 1
    assert calls[0]["admission_token"] == ADMISSION_TOKEN


def test_create_hold_con_403_admission_required_limpia_token_y_redirige_a_cola(client, fake_gateway, sign_in):
    sign_in(client, role="client")
    with client.session_transaction() as sess:
        sess["admission_tokens"] = {EVENT_ID: {"token": "token-vencido", "expires_at": "2020-01-01T00:00:00Z"}}
    fake_gateway.responses["get_event"] = _queue_event()
    fake_gateway.responses["list_seats"] = [
        {"id": SEAT_ID, "section_id": SECTION_NUM, "row_label": "A", "seat_number": 1}
    ]
    fake_gateway.responses["create_hold"] = ApiError(403, "ADMISSION_REQUIRED", "need token", "rid-adm")
    resp = client.post(f"/events/{EVENT_ID}/hold", data={"seat": SEAT_ID})
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"/events/{EVENT_ID}/waiting-room"
    with client.session_transaction() as sess:
        assert EVENT_ID not in sess.get("admission_tokens", {})

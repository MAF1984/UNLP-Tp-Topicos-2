"""Panel de administración `/admin` (spec web-admin-panel & ADR 015)."""

from urllib.parse import parse_qs, urlsplit

import pytest
from flask.testing import FlaskClient

from web_app.errors import ApiError

REFUND_ID = "11111111-1111-4111-8111-111111111111"
ORDER_ID = "22222222-2222-4222-8222-222222222222"
USER_ID = "33333333-3333-4333-8333-333333333333"

SAMPLE_REFUND = {
    "refund_id": REFUND_ID,
    "order_id": ORDER_ID,
    "payment_id": "pay-1",
    "user_id": USER_ID,
    "event_id": "44444444-4444-4444-8444-444444444444",
    "status": "REQUESTED",
    "kind": "CUSTOMER_REQUEST",
    "reason": "No puedo asistir",
    "decision_note": None,
    "decided_by": None,
    "decided_at": None,
    "version": 1,
    "created_at": "2026-12-13T18:00:00Z",
}


def _html(resp) -> str:
    return resp.get_data(as_text=True)


# --- Control de acceso RBAC ---


def test_visitante_sin_sesion_es_redirigido_al_login(client, fake_gateway):
    resp = client.get("/admin")
    assert resp.status_code == 302
    destino = urlsplit(resp.headers["Location"])
    assert destino.path == "/login"
    assert parse_qs(destino.query) == {"next": ["/admin"]}
    assert fake_gateway.calls == []


@pytest.mark.parametrize("role", ["client", "event_owner"])
@pytest.mark.parametrize(
    ("method", "path", "data"),
    [
        ("GET", "/admin", None),
        ("POST", f"/admin/refunds/{REFUND_ID}/approve", {"note": "ok"}),
        ("POST", f"/admin/refunds/{REFUND_ID}/reject", {"reason": "no"}),
        ("POST", "/admin/users/role", {"user_id": USER_ID, "role": "client"}),
        ("POST", "/admin/users/status", {"user_id": USER_ID, "is_active": "false"}),
    ],
)
def test_cliente_u_organizador_recibe_403_en_rutas_admin_sin_llamar_gateway(
    client, fake_gateway, sign_in, role, method, path, data
):
    sign_in(client, role=role)
    resp = client.open(path, method=method, data=data)
    assert resp.status_code == 403
    assert fake_gateway.calls == []


def test_acciones_admin_sin_csrf_responden_403_sin_llamar_gateway(app, fake_gateway, sign_in):
    raw = FlaskClient(app, app.response_class, use_cookies=True)
    sign_in(raw, role="admin", email="admin@ticketera.local")
    resp = raw.post(f"/admin/refunds/{REFUND_ID}/approve", data={"note": "sin csrf"})
    assert resp.status_code == 403
    assert "CSRF_INVALID" in _html(resp)
    assert fake_gateway.calls == []


# --- Listado, filtro, paginación y atajo user_id ---


def test_panel_admin_lista_devoluciones_con_filtro_por_defecto_requested(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [SAMPLE_REFUND], "total": 1, "page": 1, "page_size": 20}
    fake_gateway.responses["get_event"] = {"id": SAMPLE_REFUND["event_id"], "title": "Festival de Jazz LP"}
    fake_gateway.responses["list_admin_users"] = {
        "items": [{"id": USER_ID, "email": "comprador@ejemplo.com", "role": "client", "is_active": True}],
        "total": 1,
        "page": 1,
        "page_size": 20,
    }
    resp = client.get("/admin")
    assert resp.status_code == 200
    html = _html(resp)
    assert "Festival de Jazz LP" in html
    assert "comprador@ejemplo.com" in html
    assert "Solicitud de cliente" in html
    assert "No puedo asistir" in html
    assert f"user_id={USER_ID}" in html
    assert fake_gateway.calls_to("list_refunds") == [{"status": "REQUESTED", "page": 1, "page_size": 20}]


def test_panel_admin_degrada_si_evento_no_responde_al_enriquecer_devolucion(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [SAMPLE_REFUND], "total": 1, "page": 1, "page_size": 20}
    fake_gateway.responses["get_event"] = ApiError(404, "EVENT_NOT_FOUND", "not found", "rid-ev")
    resp = client.get("/admin")
    assert resp.status_code == 200
    html = _html(resp)
    assert ORDER_ID[:8] in html
    assert "No puedo asistir" in html


def test_panel_admin_lista_y_busca_usuarios_por_correo_y_rol(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    fake_gateway.responses["list_admin_users"] = {
        "items": [
            {"id": USER_ID, "email": "ana.cliente@ejemplo.com", "role": "client", "is_active": True},
            {"id": "55555555-5555-4555-8555-555555555555", "email": "bloqueado@ejemplo.com", "role": "event_owner", "is_active": False},
        ],
        "total": 2,
        "page": 1,
        "page_size": 20,
    }
    resp = client.get("/admin?user_q=ejemplo&user_role=client")
    assert resp.status_code == 200
    html = _html(resp)
    assert "ana.cliente@ejemplo.com" in html
    assert "Habilitado" in html
    assert "Deshabilitado" in html
    assert fake_gateway.calls_to("list_admin_users")[0] == {
        "q": "ejemplo",
        "role": "client",
        "page": 1,
        "page_size": 20,
    }


def test_panel_admin_resuelve_correo_del_solicitante_por_ids_cuando_no_esta_en_pagina_1(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [SAMPLE_REFUND], "total": 1, "page": 1, "page_size": 20}
    fake_gateway.responses["get_event"] = {"id": SAMPLE_REFUND["event_id"], "title": "Recital Paginado"}

    def _users_response(*, q=None, role=None, ids=None, page=1, page_size=20):
        if ids and USER_ID in ids:
            return {
                "items": [{"id": USER_ID, "email": "en-pagina-2@ejemplo.com", "role": "client", "is_active": True}],
                "total": 1,
                "page": 1,
                "page_size": 50,
            }
        return {"items": [], "total": 406, "page": page, "page_size": page_size}

    fake_gateway.responses["list_admin_users"] = _users_response
    resp = client.get("/admin")
    assert resp.status_code == 200
    assert "en-pagina-2@ejemplo.com" in _html(resp)


def test_panel_admin_filtra_por_estado_y_pagina(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 45, "page": 2, "page_size": 20}
    resp = client.get("/admin?status=ALL&page=2")
    assert resp.status_code == 200
    assert fake_gateway.calls_to("list_refunds") == [{"status": None, "page": 2, "page_size": 20}]
    html = _html(resp)
    assert "Anterior" in html
    assert "Siguiente" in html


def test_atajo_user_id_precarga_formularios_de_gestion_de_usuarios(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    resp = client.get(f"/admin?user_id={USER_ID}")
    assert resp.status_code == 200
    assert _html(resp).count(f'value="{USER_ID}"') >= 2


# --- Aprobar y rechazar devoluciones ---


def test_admin_aprueba_devolucion_y_muestra_confirmacion(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["approve_refund"] = {**SAMPLE_REFUND, "status": "REFUND_IN_PROGRESS"}
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post(f"/admin/refunds/{REFUND_ID}/approve", data={"note": "Comprobante OK"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/admin")
    assert fake_gateway.calls_to("approve_refund") == [{"refund_id": REFUND_ID, "note": "Comprobante OK"}]
    assert "aprobada" in _html(client.get("/admin")).lower()


def test_admin_rechaza_devolucion_con_motivo(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["reject_refund"] = {**SAMPLE_REFUND, "status": "REJECTED"}
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post(f"/admin/refunds/{REFUND_ID}/reject", data={"reason": "Fuera de plazo"})
    assert resp.status_code == 302
    assert fake_gateway.calls_to("reject_refund") == [{"refund_id": REFUND_ID, "reason": "Fuera de plazo"}]
    assert "rechazada" in _html(client.get("/admin")).lower()


def test_rechazo_sin_motivo_no_invoca_gateway(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post(f"/admin/refunds/{REFUND_ID}/reject", data={"reason": "   "})
    assert resp.status_code == 302
    assert fake_gateway.calls_to("reject_refund") == []
    assert "motivo" in _html(client.get("/admin")).lower()


def test_devolucion_ya_procesada_409_muestra_aviso_amigable(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["approve_refund"] = ApiError(409, "REFUND_INVALID_STATE", "already decided", "rid-409")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post(f"/admin/refunds/{REFUND_ID}/approve", data={"note": ""})
    assert resp.status_code == 302
    assert "ya fue procesada" in _html(client.get("/admin")).lower()


def test_aprobar_con_refund_id_invalido_no_invoca_gateway(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post("/admin/refunds/no-es-uuid/approve", data={})
    assert resp.status_code == 302
    assert fake_gateway.calls_to("approve_refund") == []
    assert "uuid" in _html(client.get("/admin")).lower()


# --- Gestión de usuarios (rol y estado activo) ---


def test_admin_cambia_rol_de_usuario_exitosamente(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["update_user_role"] = {"id": USER_ID, "email": "u@ej.com", "role": "event_owner"}
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post("/admin/users/role", data={"user_id": USER_ID, "role": "event_owner"})
    assert resp.status_code == 302
    assert fake_gateway.calls_to("update_user_role") == [{"user_id": USER_ID, "role": "event_owner"}]
    assert "rol actualizado" in _html(client.get("/admin")).lower()


def test_admin_cambia_estado_activo_de_usuario_con_booleano(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["update_user_status"] = {"id": USER_ID, "email": "u@ej.com", "is_active": False}
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post("/admin/users/status", data={"user_id": USER_ID, "is_active": "false"})
    assert resp.status_code == 302
    assert fake_gateway.calls_to("update_user_status") == [{"user_id": USER_ID, "is_active": False}]
    assert "estado actualizado" in _html(client.get("/admin")).lower()


def test_proteccion_ultimo_admin_409_muestra_mensaje_claro(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["update_user_status"] = ApiError(409, "LAST_ADMIN_PROTECTED", "last admin", "rid-last")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post("/admin/users/status", data={"user_id": USER_ID, "is_active": "false"})
    assert resp.status_code == 302
    assert "último administrador activo" in _html(client.get("/admin")).lower()


def test_usuario_no_encontrado_404_muestra_mensaje_claro(client, fake_gateway, sign_in):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["update_user_role"] = ApiError(404, "USER_NOT_FOUND", "missing", "rid-404")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post("/admin/users/role", data={"user_id": USER_ID, "role": "client"})
    assert resp.status_code == 302
    assert "no encontramos ningún usuario" in _html(client.get("/admin")).lower()


@pytest.mark.parametrize("endpoint,extra", [("/admin/users/role", {"role": "client"}), ("/admin/users/status", {"is_active": "true"})])
def test_uuid_invalido_al_gestionar_usuario_no_llama_al_gateway(client, fake_gateway, sign_in, endpoint, extra):
    sign_in(client, role="admin", email="admin@ticketera.local")
    fake_gateway.responses["list_refunds"] = {"items": [], "total": 0, "page": 1, "page_size": 20}

    resp = client.post(endpoint, data={"user_id": "no-es-un-uuid", **extra})
    assert resp.status_code == 302
    assert fake_gateway.calls == []
    assert "uuid" in _html(client.get("/admin")).lower()

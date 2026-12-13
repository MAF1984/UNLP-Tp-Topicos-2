"""Protección CSRF por sesión, rotación en login/logout y cabeceras de seguridad HTTP (ADR 015)."""

import re

import pytest
from flask import Response
from flask.testing import FlaskClient

from web_app.csrf import CSRF_FORM_FIELD, CSRF_HEADER_NAME, CSRF_SESSION_KEY

TOKEN_PAIR = {
    "access_token": "eyJ.token-de-acceso.firma",
    "refresh_token": "token-de-refresco-opaco-123",
    "token_type": "bearer",
    "expires_in": 900,
}


def _extract_csrf_from_html(html: str) -> str:
    match = re.search(rf'name="{CSRF_FORM_FIELD}"\s+value="([^"]+)"', html)
    assert match, f"No se encontró el campo oculto {CSRF_FORM_FIELD} en el HTML"
    return match.group(1)


@pytest.fixture
def raw_client(app):
    """Cliente sin inyección automática de CSRF para probar el rechazo real del middleware."""
    return FlaskClient(app, app.response_class, use_cookies=True)


@pytest.fixture
def mutation_routes(app):
    @app.route("/_prueba/mutacion", methods=["POST", "PUT", "PATCH", "DELETE"])
    def _mutacion():
        return Response("ok", status=200)


# --- Rechazo de mutaciones sin token o con token adulterado ---


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutacion_sin_token_csrf_responde_403_sin_invocar_gateway(raw_client, fake_gateway, mutation_routes, method):
    resp = raw_client.open("/_prueba/mutacion", method=method)
    assert resp.status_code == 403
    html = resp.get_data(as_text=True)
    assert "CSRF_INVALID" in html
    assert resp.headers["X-Request-ID"] in html
    assert fake_gateway.calls == []


def test_post_login_sin_token_csrf_responde_403_sin_invocar_gateway(raw_client, fake_gateway):
    fake_gateway.responses["login"] = TOKEN_PAIR
    resp = raw_client.post("/login", data={"email": "persona@ejemplo.com", "password": "contrasena-larga-123"})
    assert resp.status_code == 403
    assert "CSRF_INVALID" in resp.get_data(as_text=True)
    assert fake_gateway.calls == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutacion_con_token_csrf_adulterado_responde_403(raw_client, fake_gateway, mutation_routes, method):
    with raw_client.session_transaction() as sess:
        sess[CSRF_SESSION_KEY] = "token-valido-en-sesion"
    resp = raw_client.open(
        "/_prueba/mutacion",
        method=method,
        headers={CSRF_HEADER_NAME: "token-adulterado"},
    )
    assert resp.status_code == 403
    assert "CSRF_INVALID" in resp.get_data(as_text=True)
    assert fake_gateway.calls == []


# --- Aceptación vía formulario y vía cabecera HTMX ---


def test_formulario_html_incluye_token_csrf_y_acepta_envio_valido(raw_client, fake_gateway):
    fake_gateway.responses["register"] = {"id": "u1"}
    form_page = raw_client.get("/register")
    assert form_page.status_code == 200
    token = _extract_csrf_from_html(form_page.get_data(as_text=True))

    resp = raw_client.post(
        "/register",
        data={
            "email": "nueva@ejemplo.com",
            "password": "contrasena-larga-123",
            "role": "client",
            CSRF_FORM_FIELD: token,
        },
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")
    assert len(fake_gateway.calls_to("register")) == 1


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutacion_htmx_con_cabecera_x_csrf_token_valido_procede(raw_client, mutation_routes, method):
    with raw_client.session_transaction() as sess:
        sess[CSRF_SESSION_KEY] = "token-htmx-123"
    resp = raw_client.open(
        "/_prueba/mutacion",
        method=method,
        headers={CSRF_HEADER_NAME: "token-htmx-123"},
    )
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "ok"


def test_usuario_autenticado_recibe_hx_headers_con_csrf_en_body(raw_client, sign_in):
    sign_in(raw_client, role="client")
    resp = raw_client.get("/login")
    html = resp.get_data(as_text=True)
    with raw_client.session_transaction() as sess:
        expected = sess[CSRF_SESSION_KEY]
    assert f'hx-headers=\'{{"X-CSRF-Token": "{expected}"}}\'' in html or f'"X-CSRF-Token": "{expected}"' in html


# --- Rotación en login y logout ---


def test_token_csrf_rota_en_login_y_logout_e_invalida_el_anterior(raw_client, fake_gateway):
    fake_gateway.responses["login"] = TOKEN_PAIR
    fake_gateway.responses["me"] = {"id": "u1", "email": "persona@ejemplo.com", "role": "client", "is_active": True}
    fake_gateway.responses["logout"] = None

    # Token inicial T0 en sesión anónima
    t0 = _extract_csrf_from_html(raw_client.get("/login").get_data(as_text=True))

    # Login con T0 -> rota a T1 != T0
    login_resp = raw_client.post(
        "/login",
        data={"email": "persona@ejemplo.com", "password": "contrasena-larga-123", CSRF_FORM_FIELD: t0},
    )
    assert login_resp.status_code == 302
    with raw_client.session_transaction() as sess:
        t1 = sess.get(CSRF_SESSION_KEY)
    assert t1 and t1 != t0

    # El token previo T0 ya no sirve tras el login
    stale_resp = raw_client.post("/logout", data={CSRF_FORM_FIELD: t0})
    assert stale_resp.status_code == 403
    assert "CSRF_INVALID" in stale_resp.get_data(as_text=True)

    # Logout con T1 -> limpia sesión y el siguiente formulario emite T2 != T1
    logout_resp = raw_client.post("/logout", data={CSRF_FORM_FIELD: t1})
    assert logout_resp.status_code == 302
    t2 = _extract_csrf_from_html(raw_client.get("/login").get_data(as_text=True))
    assert t2 != t1
    assert t2 != t0


# --- Cabeceras de seguridad HTTP ---


def test_respuestas_web_incluyen_cabeceras_de_seguridad_estandar(raw_client):
    for path in ("/login", "/health", "/no-existe"):
        resp = raw_client.get(path)
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert resp.headers["Content-Security-Policy"] == "frame-ancestors 'none'"

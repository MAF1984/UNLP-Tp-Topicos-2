"""Registro, login, logout y control de acceso por rol (spec web-session-auth)."""

from urllib.parse import parse_qs, urlsplit

import pytest

from web_app.errors import ApiError

ACCESS = "eyJ.token-de-acceso.firma"
REFRESH = "token-de-refresco-opaco-123"
PASSWORD = "contrasena-larga-123"
TOKEN_PAIR = {"access_token": ACCESS, "refresh_token": REFRESH, "token_type": "bearer", "expires_in": 900}


def _html(resp):
    return resp.get_data(as_text=True)


def _error(status, code, message="m", retry_after=None):
    return ApiError(status, code, message, "rid", retry_after)


def _redis_keys(redis_client):
    return sorted(k.decode() for k in redis_client.keys("*"))


def _configure_login(fake, role="client", email="persona@ejemplo.com"):
    fake.responses["login"] = TOKEN_PAIR
    fake.responses["me"] = {"id": "u1", "email": email, "role": role, "is_active": True}
    fake.responses["logout"] = None


# --- Registro ---


def test_el_formulario_de_registro_ofrece_cliente_y_owner_pero_no_admin(client):
    html = _html(client.get("/register"))
    assert 'value="client"' in html
    assert 'value="event_owner"' in html
    assert "admin" not in html.lower().replace("administr", "")


def test_registro_exitoso_redirige_al_login_con_aviso(client, fake_gateway):
    """GIVEN datos válidos WHEN el Gateway responde 201 THEN redirige al login con aviso de cuenta creada."""
    fake_gateway.responses["register"] = {"id": "u1"}
    resp = client.post("/register", data={"email": "nueva@ejemplo.com", "password": PASSWORD, "role": "client"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")
    assert fake_gateway.calls_to("register") == [{"email": "nueva@ejemplo.com", "password": PASSWORD, "role": "client"}]
    assert "Cuenta creada" in _html(client.get("/login"))


def test_registro_de_un_event_owner(client, fake_gateway):
    fake_gateway.responses["register"] = {"id": "u1"}
    client.post("/register", data={"email": "owner@ejemplo.com", "password": PASSWORD, "role": "event_owner"})
    assert fake_gateway.calls_to("register")[0]["role"] == "event_owner"


@pytest.mark.parametrize("rol", ["admin", "", "cualquiera"])
def test_un_rol_no_permitido_se_rechaza_sin_llamar_al_gateway(client, fake_gateway, rol):
    resp = client.post("/register", data={"email": "x@ejemplo.com", "password": PASSWORD, "role": rol})
    assert resp.status_code == 422
    assert fake_gateway.calls_to("register") == []


def test_registro_con_email_existente_vuelve_al_formulario(client, fake_gateway):
    """GIVEN un email existente WHEN el Gateway responde 409 THEN muestra que ya está registrado."""
    fake_gateway.responses["register"] = _error(409, "EMAIL_ALREADY_EXISTS")
    resp = client.post("/register", data={"email": "dup@ejemplo.com", "password": PASSWORD, "role": "client"})
    assert resp.status_code == 409
    assert "ya está registrado" in _html(resp)
    assert 'value="dup@ejemplo.com"' in _html(resp)


def test_registro_con_contrasena_invalida_conserva_el_email_y_no_la_contrasena(client, fake_gateway):
    fake_gateway.responses["register"] = _error(422, "VALIDATION_ERROR")
    resp = client.post("/register", data={"email": "corta@ejemplo.com", "password": "corta", "role": "client"})
    html = _html(resp)
    assert resp.status_code == 422
    assert "Revisá los datos ingresados" in html
    assert 'value="corta@ejemplo.com"' in html
    assert "corta</" not in html and 'value="corta"' not in html


# --- Login ---


def test_login_exitoso_crea_la_sesion_sin_exponer_tokens(client, fake_gateway, redis_client):
    """GIVEN credenciales válidas WHEN se envía el login THEN cookie HttpOnly, sin JWT en las respuestas, redirige."""
    _configure_login(fake_gateway)
    resp = client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    cookies = resp.headers.getlist("Set-Cookie")
    assert len(cookies) == 1
    assert cookies[0].startswith("byteticket_session=")
    assert "HttpOnly" in cookies[0]
    assert "SameSite=Lax" in cookies[0]
    todo = _html(resp) + str(dict(resp.headers)) + str(cookies)
    assert ACCESS not in todo and REFRESH not in todo
    with client.session_transaction() as sess:
        assert (sess["role"], sess["email"]) == ("client", "persona@ejemplo.com")
        assert ACCESS not in str(dict(sess)) and REFRESH not in str(dict(sess))  # los tokens van al almacén aparte


def test_el_html_de_las_paginas_posteriores_al_login_no_contiene_tokens(client, fake_gateway):
    _configure_login(fake_gateway)
    client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    for path in ("/login", "/register", "/no-existe"):
        resp = client.get(path)
        assert ACCESS not in _html(resp) and REFRESH not in _html(resp)
        assert ACCESS not in str(dict(resp.headers))


def test_los_tokens_quedan_en_el_servidor_bajo_el_prefijo_de_sesion(client, fake_gateway, redis_client):
    _configure_login(fake_gateway)
    client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    keys = _redis_keys(redis_client)
    assert len(keys) == 2
    assert all(k.startswith("byteticket:session:") for k in keys)


def test_login_rota_el_id_de_sesion(client, fake_gateway, redis_client):
    """GIVEN una sesión previa WHEN el usuario inicia sesión THEN la sesión usa un identificador nuevo."""
    _configure_login(fake_gateway)
    with client.session_transaction() as sess:
        sess["visita"] = "anonima"
        previo = sess.sid
    client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    with client.session_transaction() as sess:
        assert sess.sid != previo
        assert sess["role"] == "client"
    assert f"byteticket:session:{previo}" not in _redis_keys(redis_client)


@pytest.mark.parametrize(
    ("destino", "esperado"),
    [("/_prueba/tickets", "/_prueba/tickets"), ("//evil.example", "/"), ("https://evil.example", "/"), ("/\\evil", "/"), ("javascript:alert(1)", "/"), ("", "/")],
)
def test_login_redirige_solo_a_rutas_internas(client, fake_gateway, destino, esperado):
    _configure_login(fake_gateway)
    resp = client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD, "next": destino})
    assert resp.headers["Location"] == esperado


def test_login_con_credenciales_invalidas_no_crea_sesion(client, fake_gateway, redis_client):
    """GIVEN credenciales inválidas WHEN el Gateway responde 401 THEN mensaje claro y ninguna sesión autenticada."""
    fake_gateway.responses["login"] = _error(401, "INVALID_CREDENTIALS")
    resp = client.post("/login", data={"email": "persona@ejemplo.com", "password": "mala"})
    assert resp.status_code == 401
    assert "no son correctos" in _html(resp)
    assert 'value="persona@ejemplo.com"' in _html(resp)
    assert [k for k in _redis_keys(redis_client) if ":tokens:" in k] == []
    with client.session_transaction() as sess:
        assert "role" not in sess
        assert "email" not in sess


def test_cuenta_bloqueada_indica_los_segundos_de_espera(client, fake_gateway):
    """GIVEN 429 con Retry-After: 60 WHEN se envía el login THEN informa el bloqueo y los segundos."""
    fake_gateway.responses["login"] = _error(429, "ACCOUNT_LOCKED", retry_after=60)
    resp = client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    assert resp.status_code == 429
    assert "bloqueada" in _html(resp)
    assert "60 segundos" in _html(resp)


def test_login_con_datos_invalidos_vuelve_al_formulario(client, fake_gateway):
    fake_gateway.responses["login"] = _error(422, "VALIDATION_ERROR")
    resp = client.post("/login", data={"email": "no-es-un-email", "password": PASSWORD})
    assert resp.status_code == 422
    assert "Revisá los datos ingresados" in _html(resp)


def test_un_servicio_caido_en_el_login_es_una_pagina_503(client, fake_gateway):
    fake_gateway.responses["login"] = _error(503, "UPSTREAM_UNAVAILABLE")
    resp = client.post("/login", data={"email": "persona@ejemplo.com", "password": PASSWORD})
    assert resp.status_code == 503


def test_login_de_un_admin_crea_sesion_y_redirige_al_panel_admin(client, fake_gateway, redis_client):
    """GIVEN credenciales de un admin WHEN envía el login THEN crea sesión admin sin tokens en HTML y va a /admin."""
    _configure_login(fake_gateway, role="admin", email="admin@ticketera.local")
    resp = client.post("/login", data={"email": "admin@ticketera.local", "password": PASSWORD})
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/admin"
    assert ACCESS not in _html(resp) and REFRESH not in _html(resp)
    with client.session_transaction() as sess:
        assert (sess["role"], sess["email"]) == ("admin", "admin@ticketera.local")
    fake_gateway.responses["list_events"] = {"items": [], "total": 0, "page": 1, "page_size": 20}
    home_html = _html(client.get("/"))
    assert "Administrador" in home_html
    assert "Administración" in home_html
    assert "Mi reserva" not in home_html
    assert "Mis eventos" not in home_html


# El comportamiento de /login con una sesión abierta (cambio de cuenta) se prueba en test_account_switch.py.


# --- Logout ---


def test_logout_revoca_en_el_gateway_y_destruye_la_sesion(client, fake_gateway, redis_client, sign_in):
    """GIVEN un usuario con sesión WHEN hace logout THEN llama a /auth/logout, destruye la sesión y va al inicio."""
    fake_gateway.responses["logout"] = None
    sign_in(client, refresh="refresco-a-revocar")
    resp = client.post("/logout")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    assert fake_gateway.calls_to("logout") == [{"refresh_token": "refresco-a-revocar"}]
    assert _redis_keys(redis_client) == []


def test_logout_con_el_gateway_caido_destruye_la_sesion_igual(client, fake_gateway, redis_client, sign_in):
    fake_gateway.responses["logout"] = _error(503, "UPSTREAM_UNAVAILABLE")
    sign_in(client)
    resp = client.post("/logout")
    assert resp.status_code == 302
    assert _redis_keys(redis_client) == []
    with client.session_transaction() as sess:
        assert "role" not in sess


def test_logout_sin_sesion_no_llama_al_gateway(client, fake_gateway):
    resp = client.post("/logout")
    assert resp.status_code == 302
    assert fake_gateway.calls_to("logout") == []


def test_logout_solo_acepta_post(client):
    assert client.get("/logout").status_code == 405


# --- Acceso por rol ---


@pytest.fixture
def rutas_protegidas(app):
    from web_app.access import login_required, role_required

    @app.get("/_prueba/tickets")
    @login_required
    def tickets():
        return "tickets"

    @app.post("/_prueba/accion")
    @login_required
    def accion():
        return "ok"

    @app.get("/_prueba/owner")
    @role_required("event_owner")
    def panel_owner():
        return "panel"


def test_pagina_protegida_sin_sesion_redirige_al_login_y_recuerda_el_destino(client, rutas_protegidas):
    """GIVEN un visitante sin sesión WHEN abre una página protegida THEN lo lleva al login."""
    resp = client.get("/_prueba/tickets")
    destino = urlsplit(resp.headers["Location"])
    assert resp.status_code == 302
    assert destino.path == "/login"
    assert parse_qs(destino.query) == {"next": ["/_prueba/tickets"]}


def test_un_post_protegido_sin_sesion_va_al_login_sin_destino(client, rutas_protegidas):
    resp = client.post("/_prueba/accion")
    assert resp.headers["Location"] == "/login"


def test_un_cliente_en_el_panel_del_owner_recibe_403_sin_llamar_al_gateway(client, fake_gateway, sign_in, rutas_protegidas):
    """GIVEN un usuario client WHEN abre el panel del owner THEN 403 con mensaje claro."""
    sign_in(client, role="client")
    resp = client.get("/_prueba/owner")
    assert resp.status_code == 403
    assert "permiso" in _html(resp)
    assert fake_gateway.calls == []


def test_el_owner_entra_a_su_panel(client, sign_in, rutas_protegidas):
    sign_in(client, role="event_owner")
    assert client.get("/_prueba/owner").status_code == 200


def test_el_panel_del_owner_sin_sesion_pide_login(client, rutas_protegidas):
    assert client.get("/_prueba/owner").status_code == 302


def test_sesion_con_rol_pero_sin_tokens_se_trata_como_expirada(client, redis_client, rutas_protegidas):
    """GIVEN una sesión cuyos tokens ya no están en el servidor WHEN abre una página protegida THEN va al login."""
    with client.session_transaction() as sess:
        sess["role"] = "client"
    resp = client.get("/_prueba/tickets")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login")

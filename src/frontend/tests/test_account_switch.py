"""Login por rol, navegación según el rol y cambio de cuenta con una sesión abierta (spec web-session-auth)."""

import re

import pytest

from tests.purchase_support import EVENT_ID, configure_event
from web_app.errors import ApiError

PASSWORD = "contrasena-larga-123"
EMPTY_PAGE = {"items": [], "total": 0, "page": 1, "page_size": 20}


def _html(resp):
    return resp.get_data(as_text=True)


def _nav(html):
    return re.search(r"<nav>.*?</nav>", html, re.DOTALL).group(0)


def _login(client, fake, email, role, access, refresh):
    fake.responses["login"] = {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": 900}
    fake.responses["me"] = {"id": "u", "email": email, "role": role, "is_active": True}
    fake.responses.setdefault("logout", None)
    return client.post("/login", data={"email": email, "password": PASSWORD})


@pytest.fixture
def pages(fake_gateway):
    fake_gateway.responses["list_events"] = EMPTY_PAGE
    fake_gateway.responses["list_my_events"] = EMPTY_PAGE
    configure_event(fake_gateway)
    return fake_gateway


def _token_keys(redis_client):
    return [k for k in redis_client.keys("*") if b":tokens:" in k]


# --- Cadena completa: login real -> rol en la sesión -> navegación -> acceso (cobertura que faltaba) ---


def test_tras_loguearse_como_owner_ve_su_navegacion_y_entra_al_panel(client, pages):
    """GIVEN el login de un event_owner WHEN abre el inicio y el panel THEN ve sus enlaces y el panel abre (200)."""
    assert _login(client, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O").status_code == 302
    with client.session_transaction() as sess:
        assert sess["role"] == "event_owner"
    nav = _nav(_html(client.get("/")))
    assert "Mis eventos" in nav and "Nuevo evento" in nav and "owner@ejemplo.com" in nav
    assert "Mi reserva" not in nav and "Mis tickets" not in nav
    assert client.get("/owner/events").status_code == 200


def test_tras_loguearse_como_cliente_ve_su_navegacion_y_no_entra_al_panel(client, pages):
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    nav = _nav(_html(client.get("/")))
    assert "Mi reserva" in nav and "Mis tickets" in nav and "cliente@ejemplo.com" in nav
    assert "Mis eventos" not in nav and "Nuevo evento" not in nav
    assert client.get("/owner/events").status_code == 403


def test_el_owner_logueado_no_ve_controles_de_compra_en_ningun_evento(client, pages):
    _login(client, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O")
    html = _html(client.get(f"/events/{EVENT_ID}"))
    for senal in ('name="seat"', "idempotency_key", "Retener", "Ingresá para comprar", "Mi reserva", "Mis tickets"):
        assert senal not in html, senal


def test_el_encabezado_indica_el_tipo_de_cuenta_activa(client, pages):
    """La navegación identifica con qué cuenta se está operando: email y tipo (Cliente u Organizador)."""
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    assert "cliente@ejemplo.com" in _nav(_html(client.get("/"))) and "Cliente" in _nav(_html(client.get("/")))
    other = client.application.test_client()
    _login(other, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O")
    assert "Organizador" in _nav(_html(other.get("/")))


# --- Cambio de cuenta con una sesión abierta ---


def test_con_una_sesion_abierta_el_login_muestra_el_formulario_y_la_cuenta_activa(client, pages):
    """GIVEN una sesión de cliente abierta WHEN abre /login THEN ve el formulario y con qué cuenta está (no una redirección)."""
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    resp = client.get("/login")
    html = _html(resp)
    assert resp.status_code == 200
    assert 'name="password"' in html and 'name="email"' in html
    assert "Ya iniciaste sesión como" in html and "cliente@ejemplo.com" in html and "Cliente" in html
    assert "reemplaza" in html  # avisa que entrar con otra cuenta cierra la actual


def test_sin_sesion_el_login_no_muestra_el_aviso_de_cuenta_activa(client):
    assert "Ya iniciaste sesión" not in _html(client.get("/login"))


def test_entrar_como_owner_con_una_sesion_de_cliente_reemplaza_la_sesion(client, pages, redis_client):
    """GIVEN una sesión de cliente WHEN inicia sesión como owner THEN pasa a ser owner y la del cliente se limpia."""
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    with client.session_transaction() as sess:
        sid_cliente = sess.sid
    resp = _login(client, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O")
    assert resp.status_code == 302
    nav = _nav(_html(client.get("/")))
    assert "Mis eventos" in nav and "Mi reserva" not in nav and "owner@ejemplo.com" in nav
    assert client.get("/owner/events").status_code == 200
    # nada de la cuenta anterior queda en el servidor
    assert client.application.extensions["tokens"].get(sid_cliente) is None
    assert len(_token_keys(redis_client)) == 1
    # y su refresh token se revoca en el Gateway (el del owner, que acaba de emitirse, no)
    assert pages.calls_to("logout") == [{"refresh_token": "ref-C"}]


def test_el_cambio_de_cuenta_funciona_aunque_no_se_pueda_revocar_la_anterior(client, pages, redis_client):
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    pages.responses["logout"] = ApiError(503, "UPSTREAM_UNAVAILABLE", "caído", "r")
    assert _login(client, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O").status_code == 302
    assert len(_token_keys(redis_client)) == 1
    assert "Mis eventos" in _nav(_html(client.get("/")))


def test_un_login_fallido_no_cierra_la_sesion_actual(client, pages, redis_client):
    """Credenciales inválidas sobre una sesión abierta: la sesión actual sigue intacta."""
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    pages.responses["login"] = ApiError(401, "INVALID_CREDENTIALS", "m", "r")
    resp = client.post("/login", data={"email": "owner@ejemplo.com", "password": "mala-contrasena"})
    assert resp.status_code == 401
    assert "Mi reserva" in _nav(_html(client.get("/")))
    assert pages.calls_to("logout") == []
    assert len(_token_keys(redis_client)) == 1


def test_el_login_sobre_una_sesion_sin_tokens_no_intenta_revocar_nada(client, pages):
    with client.session_transaction() as sess:
        sess["role"], sess["email"] = "client", "cliente@ejemplo.com"  # sesión vencida: sin tokens en el servidor
    assert _login(client, pages, "owner@ejemplo.com", "event_owner", "acc-O", "ref-O").status_code == 302
    assert pages.calls_to("logout") == []
    assert "Mis eventos" in _nav(_html(client.get("/")))


def test_un_admin_que_entra_sobre_una_sesion_abierta_reemplaza_la_anterior_y_va_al_panel_admin(
    client, pages, redis_client
):
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    resp = _login(client, pages, "admin@ejemplo.com", "admin", "acc-A", "ref-A")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/admin"
    assert len(_token_keys(redis_client)) == 1
    assert [c["refresh_token"] for c in pages.calls_to("logout")] == ["ref-C"]
    nav = _nav(_html(client.get("/")))
    assert "Administrador" in nav and "Administración" in nav


def test_un_rol_desconocido_que_entra_sobre_una_sesion_abierta_no_deja_ni_la_anterior_ni_la_suya(
    client, pages, redis_client
):
    _login(client, pages, "cliente@ejemplo.com", "client", "acc-C", "ref-C")
    resp = _login(client, pages, "otro@ejemplo.com", "rol_desconocido", "acc-U", "ref-U")
    assert resp.status_code == 403
    assert _token_keys(redis_client) == []
    assert sorted(c["refresh_token"] for c in pages.calls_to("logout")) == ["ref-C", "ref-U"]

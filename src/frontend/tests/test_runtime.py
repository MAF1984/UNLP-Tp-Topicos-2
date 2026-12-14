"""Comportamiento operativo de ByteTicket (spec web-app-runtime)."""

import json
import re
import uuid
from pathlib import Path

import fakeredis
import pytest
from flask import redirect, session

from web_app import create_app

UNREACHABLE_REDIS = "redis://127.0.0.1:1/1"
UNREACHABLE_GATEWAY = "http://127.0.0.1:1"


@pytest.fixture
def app_without_redis(base_settings):
    return create_app({**base_settings, "SESSION_REDIS_URL": UNREACHABLE_REDIS, "TESTING": True})


def test_arranque_sin_clave_de_sesion_falla_nombrando_la_variable(monkeypatch):
    """GIVEN la clave de sesión sin definir WHEN se intenta arrancar la web THEN falla indicando WEB_SECRET_KEY."""
    monkeypatch.delenv("WEB_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="WEB_SECRET_KEY"):
        create_app({"SESSION_REDIS_URL": UNREACHABLE_REDIS})


def test_arranque_con_clave_de_sesion_toma_la_configuracion_del_entorno(monkeypatch):
    """GIVEN las variables de entorno definidas WHEN se crea la app THEN usa la clave y las URL del entorno."""
    monkeypatch.setenv("WEB_SECRET_KEY", "desde-el-entorno")
    monkeypatch.setenv("GATEWAY_URL", "http://gateway.interno:8000")
    monkeypatch.setenv("SESSION_REDIS_URL", UNREACHABLE_REDIS)
    app = create_app()
    assert app.config["SECRET_KEY"] == "desde-el-entorno"
    assert app.config["GATEWAY_URL"] == "http://gateway.interno:8000"
    assert app.config["GATEWAY_TIMEOUT_S"] == 10


def test_health_responde_200_con_el_gateway_caido(base_settings, redis_client):
    """GIVEN un Gateway que no responde WHEN se consulta GET /health THEN responde 200."""
    app = create_app({**base_settings, "GATEWAY_URL": UNREACHABLE_GATEWAY, "SESSION_REDIS": redis_client})
    resp = app.test_client().get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok", "service": "web"}


def test_health_responde_200_con_redis_caido(app_without_redis):
    """GIVEN Redis sin respuesta WHEN se consulta GET /health THEN responde 200."""
    resp = app_without_redis.test_client().get("/health")
    assert resp.status_code == 200


def test_la_configuracion_de_sesion_usa_la_base_1_y_el_prefijo_propio(base_settings):
    """GIVEN la URL de Redis con base 1 WHEN se crea la app THEN usa esa base y el prefijo byteticket:session:."""
    app = create_app({**base_settings, "SESSION_REDIS_URL": "redis://redis:6379/1"})
    assert app.config["SESSION_KEY_PREFIX"] == "byteticket:session:"
    assert app.config["SESSION_REDIS"].connection_pool.connection_kwargs["db"] == 1


def test_las_claves_de_sesion_quedan_bajo_el_prefijo_propio(client, redis_client):
    """GIVEN un usuario con sesión WHEN se inspeccionan las claves de Redis THEN todas llevan el prefijo propio."""
    with client.session_transaction() as sess:
        sess["role"] = "client"
    keys = redis_client.keys("*")
    assert keys
    assert all(k.startswith(b"byteticket:session:") for k in keys)


def _con_sesion_previa(app):
    """Cliente con una cookie de sesión: obliga a la web a leer la sesión desde Redis."""
    client = app.test_client()
    client.set_cookie("byteticket_session", "sid-de-una-sesion-anterior")
    return client


def test_con_redis_caido_la_web_responde_503_con_el_request_id(app_without_redis):
    """GIVEN Redis sin respuesta WHEN un usuario con sesión abre una página THEN 503 con mensaje y request_id."""
    resp = _con_sesion_previa(app_without_redis).get("/")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 503
    assert "Sesión no disponible" in html
    assert resp.headers["X-Request-ID"] in html


def test_un_visitante_sin_sesion_sigue_navegando_con_redis_caido(app_without_redis):
    """GIVEN Redis caído WHEN llega un visitante sin cookie de sesión THEN no se lee Redis y la página responde."""
    assert app_without_redis.test_client().get("/health").status_code == 200
    assert app_without_redis.test_client().get("/no-existe").status_code == 404


def test_si_redis_cae_al_guardar_la_sesion_la_respuesta_es_503(base_settings):
    """GIVEN una vista que escribe la sesión WHEN Redis no responde al guardar THEN 503 y no un éxito silencioso."""
    server = fakeredis.FakeServer()
    app = create_app({**base_settings, "SESSION_REDIS": fakeredis.FakeStrictRedis(server=server), "TESTING": True})

    @app.get("/_prueba/login")
    def _login_de_prueba():
        session["role"] = "client"
        return redirect("/health")

    server.connected = False
    resp = app.test_client().get("/_prueba/login")
    assert resp.status_code == 503
    assert "Location" not in resp.headers
    assert "Sesión no disponible" in resp.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/no-existe"])
def test_una_pagina_de_error_conserva_el_titulo_y_el_encabezado_de_la_marca(client, path):
    """WHEN la web muestra una página de error THEN el título termina en ByteTicket y el encabezado lo muestra."""
    resp = client.get(path)
    html = resp.get_data(as_text=True)
    assert resp.status_code == 404
    assert re.search(r"<title>[^<]*ByteTicket</title>", html)
    assert re.search(r"<header>.*ByteTicket.*</header>", html, re.DOTALL)


def test_la_pagina_503_por_redis_caido_conserva_la_marca(app_without_redis):
    resp = _con_sesion_previa(app_without_redis).get("/")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 503
    assert re.search(r"<title>[^<]*ByteTicket</title>", html)
    assert re.search(r"<header>.*ByteTicket.*</header>", html, re.DOTALL)


def test_genera_un_request_id_si_no_llega(client):
    """GIVEN un request sin X-Request-ID WHEN la web lo atiende THEN responde con un identificador generado."""
    resp = client.get("/health")
    assert uuid.UUID(resp.headers["X-Request-ID"])


def test_reutiliza_un_request_id_valido(client):
    resp = client.get("/health", headers={"X-Request-ID": "abc-123_X.9"})
    assert resp.headers["X-Request-ID"] == "abc-123_X.9"


@pytest.mark.parametrize("invalido", ["con espacios", "x" * 65, "a/b", "ñandú"])
def test_reemplaza_un_request_id_invalido(client, invalido):
    resp = client.get("/health", headers={"X-Request-ID": invalido.encode("utf-8").decode("latin-1")})
    assert resp.headers["X-Request-ID"] != invalido
    assert uuid.UUID(resp.headers["X-Request-ID"])


def test_las_respuestas_dinamicas_llevan_no_store(client):
    """WHEN se abre cualquier página dinámica THEN la respuesta incluye Cache-Control: no-store."""
    assert client.get("/health").headers["Cache-Control"] == "no-store"
    assert client.get("/no-existe").headers["Cache-Control"] == "no-store"


def test_una_linea_json_por_request_sin_secretos(client, access_log):
    """WHEN llega un request con credenciales THEN se registra una línea JSON ADR 005 sin tokens ni cookies."""
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    resp = client.get(
        "/health?token=secreto-query-789",
        headers={
            "Authorization": "Bearer secreto-token-123",
            "Cookie": "otra=secreto-cookie-456",
            "traceparent": tp,
        },
    )
    assert resp.headers["traceparent"] == tp
    assert len(access_log) == 1
    entry = json.loads(access_log[0])
    assert set(entry) == {
        "timestamp",
        "service",
        "request_id",
        "trace_id",
        "method",
        "path",
        "route",
        "status_code",
        "duration_ms",
        "role",
        "outcome",
    }
    assert entry["service"] == "web"
    assert entry["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert entry["method"] == "GET"
    assert entry["path"] == "/health"
    assert entry["route"] == "/health"
    assert entry["status_code"] == 200
    assert entry["outcome"] == "OK"
    assert entry["duration_ms"] >= 0
    for secreto in ("secreto-token-123", "secreto-cookie-456", "secreto-query-789"):
        assert secreto not in access_log[0]


def test_tambien_se_registra_una_linea_por_request_en_errores(client, access_log):
    client.get("/no-existe")
    assert len(access_log) == 1
    entry = json.loads(access_log[0])
    assert entry["status_code"] == 404
    assert entry["outcome"] == "CLIENT_ERROR"
    assert entry["route"] == "unmatched"


def test_metrics_expone_prometheus_sin_generar_log_de_acceso(client, access_log):
    client.get("/health")
    access_log.clear()
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert 'http_server_duration_seconds_bucket{' in body
    assert 'service="web"' in body
    assert access_log == []


def test_sonarcloud_y_ci_incluyen_frontend_y_cobertura():
    """GIVEN la configuración del repo WHEN se revisa SonarCloud y CI THEN incluye src/frontend/web_app y su cobertura."""
    parents = Path(__file__).resolve().parents
    if len(parents) <= 3:
        pytest.skip("Solo disponible cuando se ejecuta desde la raíz del repositorio")
    root = parents[3]
    sonar_file = root / "sonar-project.properties"
    workflow_file = root / ".github/workflows/pr-pipeline.yml"
    if not sonar_file.is_file() or not workflow_file.is_file():
        pytest.skip("Solo disponible cuando se ejecuta desde la raíz del repositorio")

    sonar = sonar_file.read_text(encoding="utf-8")
    exclusions = next(line for line in sonar.splitlines() if line.startswith("sonar.exclusions="))
    sources = next(line for line in sonar.splitlines() if line.startswith("sonar.sources="))
    reports = next(line for line in sonar.splitlines() if line.startswith("sonar.python.coverage.reportPaths="))
    assert "src/frontend/**" not in exclusions
    assert "src/frontend/tests/**" in exclusions
    assert "src/frontend/web_app" in sources
    assert "coverage-frontend.xml" in reports

    workflow = workflow_file.read_text(encoding="utf-8")
    assert "--cov=src/frontend/web_app" in workflow
    assert "coverage-frontend.xml" in workflow

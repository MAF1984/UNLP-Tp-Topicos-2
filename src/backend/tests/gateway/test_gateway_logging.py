import json
import logging

import pytest
from gateway.test_gateway_rbac import RecordingProxy, _make_verifier
from gateway_app.main import create_gateway_app
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory


def _parse_access_logs(caplog) -> list[dict]:
    records = []
    for rec in caplog.records:
        if rec.name == "gateway.access":
            records.append(json.loads(rec.getMessage()))
    return records


@pytest.mark.asyncio
async def test_structured_logging_fields_sanitization_and_correlation(caplog):
    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)
    secret_password = "MyUltraSecretPassword99!"
    admin_tok = factory.mint(sub="usr-123", role="admin")

    with caplog.at_level(logging.INFO, logger="gateway.access"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
            # 1. Autenticada 200 con traceparent
            tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
            r_ok = await client.get(
                "/admin/ping?debug=secret",
                headers={"Authorization": f"Bearer {admin_tok}", "traceparent": tp},
            )
            assert r_ok.status_code == 200
            assert r_ok.headers["traceparent"] == tp

            # 2. X-Request-ID inválido -> regenerado como UUID
            r_bad_id = await client.post(
                "/auth/login?foo=bar",
                json={"email": "a@b.com", "password": secret_password},
                headers={"X-Request-ID": "bad/id with spaces;drop"},
            )
            assert r_bad_id.status_code == 200
            assert r_bad_id.headers["X-Request-ID"] != "bad/id with spaces;drop"

            # 3. Error 401 -> user_id null, outcome AUTH_FAILED
            r401 = await client.get("/admin/ping")
            assert r401.status_code == 401

            # 4. Error 403 -> user_id presente, outcome AUTH_FAILED
            client_tok = factory.mint(sub="usr-999", role="client")
            r403 = await client.get("/admin/ping", headers={"Authorization": f"Bearer {client_tok}"})
            assert r403.status_code == 403

            # 5. Error 404 -> outcome CLIENT_ERROR
            r404 = await client.get("/unknown/path")
            assert r404.status_code == 404

    logs = _parse_access_logs(caplog)
    assert len(logs) == 5

    # Verificar campos y ausencia de secretos en TODOS los logs
    raw_dump = json.dumps(logs)
    assert secret_password not in raw_dump
    assert admin_tok not in raw_dump
    assert "Bearer" not in raw_dump
    assert "debug=secret" not in raw_dump
    assert "foo=bar" not in raw_dump

    first = logs[0]
    assert first["service"] == "gateway"
    assert first["user_id"] == "usr-123"
    assert first["role"] == "admin"
    assert first["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert first["route"] == "/admin/ping"
    assert first["path"] == "/admin/ping"
    assert first["status_code"] == 200
    assert first["outcome"] == "OK"
    assert first["duration_ms"] >= first["auth_ms"] >= 0
    assert "T" in first["timestamp"]  # ISO 8601

    assert logs[2]["status_code"] == 401 and logs[2]["user_id"] is None and logs[2]["outcome"] == "AUTH_FAILED"
    assert logs[3]["status_code"] == 403 and logs[3]["user_id"] == "usr-999"
    assert logs[4]["status_code"] == 404 and logs[4]["outcome"] == "CLIENT_ERROR"


@pytest.mark.asyncio
async def test_gateway_records_prometheus_metrics_and_blocks_public_metrics_endpoint():
    from gateway_app.infrastructure.api.metrics import METRICS_REGISTRY
    from prometheus_client import generate_latest

    factory = TestJWTFactory()
    proxy = RecordingProxy()
    app = create_gateway_app(token_verifier=_make_verifier(factory), proxy=proxy)
    admin_tok = factory.mint(sub="usr-metrics", role="admin")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gw") as client:
        # /metrics no está en ROUTE_TABLE: debe devolver 404 en el borde público
        r_metrics = await client.get("/metrics")
        assert r_metrics.status_code == 404

        r_ok = await client.get("/admin/ping", headers={"Authorization": f"Bearer {admin_tok}"})
        assert r_ok.status_code == 200

    payload = generate_latest(METRICS_REGISTRY).decode("utf-8")
    assert 'http_server_duration_seconds_bucket{' in payload
    assert 'service="gateway"' in payload
    assert 'http_requests_total{' in payload
    assert 'http_auth_duration_seconds_bucket{' in payload

"""Observabilidad de Identity: log JSON ADR 005, propagación traceparent y /metrics Prometheus."""

import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager
from identity_app.main import create_app
from shared.jwt_factory import TestJWTFactory


@pytest.mark.asyncio
async def test_identity_structured_logging_traceparent_and_metrics(caplog):
    km = JWTKeyManager(private_key_pem=TestJWTFactory(kid="k-log").private_key_pem, kid="k-log")
    app = create_app(key_manager=km, enable_lifespan=False)
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    with caplog.at_level(logging.INFO, logger="identity.access"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://identity") as client:
            res = await client.get(
                "/.well-known/jwks.json?secret=1",
                headers={"X-Request-ID": "req-id-01", "traceparent": tp},
            )
            assert res.status_code == 200
            assert res.headers["X-Request-ID"] == "req-id-01"
            assert res.headers["traceparent"] == tp

            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert 'http_server_duration_seconds_bucket{' in metrics.text
            assert 'service="identity"' in metrics.text

    logs = [json.loads(r.getMessage()) for r in caplog.records if r.name == "identity.access"]
    assert len(logs) == 1  # /metrics no genera ruido en access log
    entry = logs[0]
    assert entry["service"] == "identity"
    assert entry["request_id"] == "req-id-01"
    assert entry["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert entry["route"] == "/.well-known/jwks.json"
    assert entry["status_code"] == 200
    assert entry["outcome"] == "OK"
    assert "secret=1" not in json.dumps(entry)
    assert "T" in entry["timestamp"]

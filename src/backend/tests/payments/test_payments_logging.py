"""Observabilidad de Payments: traceparent W3C, JSON ADR 005 y /metrics Prometheus."""

import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient

from payments_app.infrastructure.tracing import trace_id_var
from payments_app.main import create_app


@pytest.mark.asyncio
async def test_payments_structured_logging_traceparent_and_metrics(caplog):
    app = create_app()
    tp = "00-fedcba9876543210fedcba9876543210-00f067aa0ba902b7-01"

    with caplog.at_level(logging.INFO, logger="payments.access"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://payments") as client:
            res = await client.get(
                "/health",
                headers={"X-Request-ID": "req-pay-01", "traceparent": tp},
            )
            assert res.status_code in (200, 503)
            assert res.headers["X-Request-ID"] == "req-pay-01"
            assert res.headers["traceparent"] == tp
            assert trace_id_var.get() is None  # ContextVar reseteado en finally sin fuga entre requests

            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert 'http_server_duration_seconds_bucket{' in metrics.text
            assert 'service="payments"' in metrics.text

    logs = [json.loads(r.getMessage()) for r in caplog.records if r.name == "payments.access"]
    assert len(logs) == 1
    entry = logs[0]
    assert entry["service"] == "payments"
    assert entry["request_id"] == "req-pay-01"
    assert entry["trace_id"] == "fedcba9876543210fedcba9876543210"
    assert entry["route"] == "/health"
    assert "T" in entry["timestamp"]

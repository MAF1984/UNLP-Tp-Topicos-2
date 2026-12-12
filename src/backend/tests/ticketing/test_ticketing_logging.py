"""Observabilidad de Ticketing: traceparent W3C, JSON ADR 005, propagación a Payments y /metrics."""

import json
import logging

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from ticketing_app.infrastructure.adapters.payments_http_client import PaymentsHttpClient
from ticketing_app.infrastructure.tracing import request_id_var, trace_id_var, traceparent_var
from ticketing_app.main import create_app


@pytest.mark.asyncio
async def test_ticketing_structured_logging_traceparent_and_metrics(caplog):
    app = create_app()
    tp = "00-aaaa1111bbbb2222cccc3333dddd4444-00f067aa0ba902b7-01"

    with caplog.at_level(logging.INFO, logger="ticketing.access"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://ticketing") as client:
            res = await client.get(
                "/health",
                headers={"X-Request-ID": "req-tkt-01", "traceparent": tp},
            )
            assert res.status_code in (200, 503)
            assert res.headers["X-Request-ID"] == "req-tkt-01"
            assert res.headers["traceparent"] == tp
            assert trace_id_var.get() is None  # ContextVar reseteado en finally sin fuga entre requests

            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert 'http_server_duration_seconds_bucket{' in metrics.text
            assert 'service="ticketing"' in metrics.text

    logs = [json.loads(r.getMessage()) for r in caplog.records if r.name == "ticketing.access"]
    assert len(logs) == 1
    entry = logs[0]
    assert entry["service"] == "ticketing"
    assert entry["request_id"] == "req-tkt-01"
    assert entry["trace_id"] == "aaaa1111bbbb2222cccc3333dddd4444"
    assert entry["route"] == "/health"
    assert "T" in entry["timestamp"]


@pytest.mark.asyncio
async def test_payments_http_client_propagates_traceparent_and_request_id():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["x-request-id"] = request.headers.get("X-Request-ID", "")
        seen["traceparent"] = request.headers.get("traceparent", "")
        return httpx.Response(201, json={"payment_id": "pay-1", "status": "SUCCEEDED"})

    tp = "00-99998888777766665555444433332222-00f067aa0ba902b7-01"
    tok_tid = trace_id_var.set("99998888777766665555444433332222")
    tok_rid = request_id_var.set("req-out-1")
    tok_tp = traceparent_var.set(tp)
    client = PaymentsHttpClient("http://payments", transport=httpx.MockTransport(handler))
    try:
        res = await client.create_payment(order_id="ord-1", amount_minor=1000, currency="ARS")
        assert res["payment_id"] == "pay-1"
        assert seen["x-request-id"] == "req-out-1"
        assert seen["traceparent"] == tp
    finally:
        await client.aclose()
        trace_id_var.reset(tok_tid)
        request_id_var.reset(tok_rid)
        traceparent_var.reset(tok_tp)

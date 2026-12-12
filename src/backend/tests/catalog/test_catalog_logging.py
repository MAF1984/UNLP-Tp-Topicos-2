"""Observabilidad de Catalog: log JSON ADR 005, propagación traceparent y /metrics Prometheus."""

import json
import logging

import pytest
from catalog_app.main import create_app
from httpx import ASGITransport, AsyncClient


@pytest.mark.asyncio
async def test_catalog_structured_logging_traceparent_and_metrics(caplog):
    app = create_app()
    tp = "00-11112222333344445555666677778888-00f067aa0ba902b7-01"

    with caplog.at_level(logging.INFO, logger="catalog.access"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog") as client:
            res = await client.get(
                "/health?token=secret",
                headers={"X-Request-ID": "req-cat-01", "traceparent": tp},
            )
            assert res.status_code == 200
            assert res.headers["X-Request-ID"] == "req-cat-01"
            assert res.headers["traceparent"] == tp

            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert 'http_server_duration_seconds_bucket{' in metrics.text
            assert 'service="catalog"' in metrics.text

    logs = [json.loads(r.getMessage()) for r in caplog.records if r.name == "catalog.access"]
    assert len(logs) == 1
    entry = logs[0]
    assert entry["service"] == "catalog"
    assert entry["request_id"] == "req-cat-01"
    assert entry["trace_id"] == "11112222333344445555666677778888"
    assert entry["route"] == "/health"
    assert entry["status_code"] == 200
    assert entry["outcome"] == "OK"
    assert "token=secret" not in json.dumps(entry)
    assert "T" in entry["timestamp"]

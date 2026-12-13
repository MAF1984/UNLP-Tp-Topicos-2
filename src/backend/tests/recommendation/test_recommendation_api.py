"""Tests de API REST, contrato OpenAPI y observabilidad (ADR 005 & ADR 013) de Recommendation Service."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from recommendation_app.application.ports import LLMRecommendationItem, LLMRerankOutput, TokenVerifierPort
from recommendation_app.domain.models import EventProjection
from recommendation_app.infrastructure.adapters.embedding_adapter import LocalHashEmbeddingAdapter
from recommendation_app.infrastructure.adapters.llm_reranker import NoopLLMReranker
from recommendation_app.main import create_app
from tests.recommendation.test_recommendation_services import FakeLLMReranker, InMemoryCache, InMemoryRecoUoW


class FakeTokenVerifier(TokenVerifierPort):
    async def verify_token(self, token: str) -> dict[str, Any] | None:
        if token == "valid-token":
            return {"sub": "user-42", "role": "client"}
        return None


def _build_app(llm=None):
    uow = InMemoryRecoUoW()
    uow.events["ev-1"] = EventProjection(
        event_id="ev-1",
        title="Concierto Acústico en La Plata",
        description="Plan tranquilo para ir con chicos",
        category="Infantil",
        owner_id="owner-1",
        venue_city="La Plata",
        starts_at=datetime.now(UTC) + timedelta(days=5),
        status="PUBLISHED",
        embedding=(1.0, 0.0),
        purchase_count=25,
    )
    app = create_app(
        uow_factory=lambda: uow,
        embedding_port=LocalHashEmbeddingAdapter(),
        llm_reranker=llm or NoopLLMReranker(),
        cache=InMemoryCache(),
        token_verifier=FakeTokenVerifier(),
        enable_lifespan=False,
    )
    return app, uow


@pytest.mark.asyncio
async def test_health_and_limit_validation_and_auth_guards() -> None:
    app, _ = _build_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        h = await client.get("/health")
        assert h.status_code == 200
        assert h.json()["service"] == "recommendation"

        bad_low = await client.get("/recommendations?limit=0")
        assert bad_low.status_code == 422
        bad_high = await client.get("/recommendations?limit=100")
        assert bad_high.status_code == 422

        unauth_get = await client.get("/recommendations/preferences")
        assert unauth_get.status_code == 401
        unauth_patch = await client.patch("/recommendations/preferences", json={"personalization_enabled": False})
        assert unauth_patch.status_code == 401
        unauth_del = await client.delete("/recommendations/preferences/history")
        assert unauth_del.status_code == 401


@pytest.mark.asyncio
async def test_authenticated_preferences_lifecycle_and_recommendations() -> None:
    app, _ = _build_app()
    headers = {"Authorization": "Bearer valid-token"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r0 = await client.get("/recommendations/preferences", headers=headers)
        assert r0.status_code == 200
        assert r0.json()["personalization_enabled"] is True

        r1 = await client.patch(
            "/recommendations/preferences",
            headers=headers,
            json={"personalization_enabled": False},
        )
        assert r1.status_code == 200
        assert r1.json()["personalization_enabled"] is False

        r2 = await client.delete("/recommendations/preferences/history", headers=headers)
        assert r2.status_code == 200
        assert r2.json()["deleted_purchases"] == 0

        rec = await client.get("/recommendations?limit=5", headers=headers)
        assert rec.status_code == 200
        body = rec.json()
        assert len(body["items"]) == 1
        assert body["items"][0]["event_id"] == "ev-1"
        assert body["strategy"] == "popularity"


@pytest.mark.asyncio
async def test_observability_logs_traceparent_llm_metrics_and_prometheus(caplog) -> None:
    llm = FakeLLMReranker(
        output=LLMRerankOutput(
            items=(LLMRecommendationItem(event_id="ev-1", motivo="Ideal para chicos", afinidad=0.95),),
            llm_ms=120.5,
            llm_tokens=210,
        )
    )
    app, _ = _build_app(llm=llm)
    trace_id = "0123456789abcdef0123456789abcdef"
    incoming_tp = f"00-{trace_id}-1111222233334444-01"

    with caplog.at_level(logging.INFO, logger="recommendation.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/recommendations?q=chicos&limit=3",
                headers={"traceparent": incoming_tp, "X-Request-ID": "req-reco-1"},
            )
            assert resp.status_code == 200
            assert resp.headers["X-Request-ID"] == "req-reco-1"
            assert trace_id in resp.headers["traceparent"]
            assert resp.json()["items"][0]["motivo"] == "Ideal para chicos"

            metrics_resp = await client.get("/metrics")
            assert metrics_resp.status_code == 200
            assert "http_server_duration_seconds" in metrics_resp.text
            assert "llm_tokens_total" in metrics_resp.text

    parsed_logs = [json.loads(rec.getMessage()) for rec in caplog.records if rec.name == "recommendation.http"]
    assert any(
        entry["trace_id"] == trace_id
        and entry["request_id"] == "req-reco-1"
        and entry["llm_ms"] == 120.5
        and entry["llm_tokens"] == 210
        for entry in parsed_logs
    )


def test_openapi_contract_matches_fastapi_routes() -> None:
    app, _ = _build_app()
    spec_path = Path(__file__).resolve().parents[4] / "docs" / "api" / "recommendation.openapi.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))

    declared: set[tuple[str, str]] = set()
    for path, methods in spec["paths"].items():
        for method in methods:
            if method.lower() in {"get", "post", "put", "patch", "delete"}:
                declared.add((method.upper(), path))

    implemented: set[tuple[str, str]] = set()
    for path, methods in app.openapi().get("paths", {}).items():
        for method in methods:
            if method.lower() in {"get", "post", "put", "patch", "delete"}:
                implemented.add((method.upper(), path))

    assert declared == implemented

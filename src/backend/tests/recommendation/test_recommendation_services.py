"""Tests de casos de uso de Recommendation: ingesta idempotente, pipeline RAG, anti-alucinación, CB, caché y preferencias."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from recommendation_app.application.copurchase_job import CoPurchaseJob
from recommendation_app.application.ingestion_service import IngestionService
from recommendation_app.application.ports import (
    EmbeddingPort,
    LLMRecommendationItem,
    LLMRerankerPort,
    LLMRerankOutput,
    RecoCachePort,
    RecoUnitOfWork,
)
from recommendation_app.application.preference_service import PreferenceService
from recommendation_app.application.recommendation_service import RecommendationService
from recommendation_app.domain.circuit_breaker import CircuitBreaker
from recommendation_app.domain.models import EventProjection, ScoredCandidate, UserPreference, UserPurchase

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)


class InMemoryRecoUoW(RecoUnitOfWork):
    def __init__(self) -> None:
        self.inbox: set[tuple[str, str]] = set()
        self.events: dict[str, EventProjection] = {}
        self.purchases: list[UserPurchase] = []
        self.preferences: dict[str, UserPreference] = {}
        self.copurchases: dict[str, dict[str, float]] = {}

    async def __aenter__(self) -> "InMemoryRecoUoW":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def record_inbox_if_new(self, message_id: str, consumer: str) -> bool:
        key = (message_id, consumer)
        if key in self.inbox:
            return False
        self.inbox.add(key)
        return True

    async def upsert_event(self, event: EventProjection) -> None:
        existing = self.events.get(event.event_id)
        purchase_count = existing.purchase_count if existing else event.purchase_count
        self.events[event.event_id] = EventProjection(
            event_id=event.event_id,
            title=event.title,
            description=event.description,
            category=event.category,
            owner_id=event.owner_id,
            venue_city=event.venue_city,
            participants=event.participants,
            starts_at=event.starts_at,
            status=event.status,
            embedding=event.embedding,
            purchase_count=purchase_count,
        )

    async def mark_event_cancelled(self, event_id: str) -> None:
        existing = self.events.get(event_id)
        if existing:
            self.events[event_id] = EventProjection(
                event_id=existing.event_id,
                title=existing.title,
                description=existing.description,
                category=existing.category,
                owner_id=existing.owner_id,
                venue_city=existing.venue_city,
                participants=existing.participants,
                starts_at=existing.starts_at,
                status="CANCELLED",
                embedding=existing.embedding,
                purchase_count=existing.purchase_count,
            )

    async def get_event(self, event_id: str) -> EventProjection | None:
        return self.events.get(event_id)

    async def list_published_future_events(self, now: datetime) -> list[EventProjection]:
        return [ev for ev in self.events.values() if ev.status == "PUBLISHED" and ev.starts_at > now]

    async def add_purchase(self, purchase: UserPurchase) -> None:
        if any(
            p.user_id == purchase.user_id and p.event_id == purchase.event_id and p.order_id == purchase.order_id
            for p in self.purchases
        ):
            return
        self.purchases.append(purchase)
        ev = self.events.get(purchase.event_id)
        if ev:
            self.events[ev.event_id] = EventProjection(
                event_id=ev.event_id,
                title=ev.title,
                description=ev.description,
                category=ev.category,
                owner_id=ev.owner_id,
                venue_city=ev.venue_city,
                participants=ev.participants,
                starts_at=ev.starts_at,
                status=ev.status,
                embedding=ev.embedding,
                purchase_count=ev.purchase_count + 1,
            )

    async def list_user_purchases(self, user_id: str) -> list[UserPurchase]:
        return [p for p in self.purchases if p.user_id == user_id]

    async def list_all_purchases(self) -> list[UserPurchase]:
        return list(self.purchases)

    async def delete_user_purchases(self, user_id: str) -> int:
        before = len(self.purchases)
        self.purchases = [p for p in self.purchases if p.user_id != user_id]
        return before - len(self.purchases)

    async def get_user_preference(self, user_id: str) -> UserPreference | None:
        return self.preferences.get(user_id)

    async def upsert_user_preference(self, pref: UserPreference) -> UserPreference:
        self.preferences[pref.user_id] = pref
        return pref

    async def get_copurchase_scores(self, event_ids: Sequence[str]) -> dict[str, float]:
        merged: dict[str, float] = {}
        for ev_id in event_ids:
            for related_id, score in self.copurchases.get(ev_id, {}).items():
                merged[related_id] = max(merged.get(related_id, 0.0), score)
        return merged

    async def replace_copurchases(self, pairs: list[tuple[str, str, float]], computed_at: datetime) -> None:
        self.copurchases = {}
        for ev_id, rel_id, score in pairs:
            self.copurchases.setdefault(ev_id, {})[rel_id] = score


class FakeEmbedding(EmbeddingPort):
    async def embed(self, text: str) -> tuple[float, ...]:
        lower = text.lower()
        if "chicos" in lower or "acustico" in lower or "infantil" in lower:
            return (1.0, 0.0)
        if "jazz" in lower:
            return (0.0, 1.0)
        return (0.5, 0.5)


class FakeLLMReranker(LLMRerankerPort):
    def __init__(self, output: LLMRerankOutput | None = None, exc: Exception | None = None) -> None:
        self.output = output
        self.exc = exc
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return True

    async def rerank_and_explain(
        self,
        *,
        query: str | None,
        profile_summary: str,
        candidates: Sequence[ScoredCandidate],
        limit: int,
    ) -> LLMRerankOutput:
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        assert self.output is not None
        return self.output


class InMemoryCache(RecoCachePort):
    def __init__(self, *, fail: bool = False) -> None:
        self.store: dict[str, dict[str, Any]] = {}
        self.fail = fail

    async def get_json(self, key: str) -> dict[str, Any] | None:
        if self.fail:
            raise RuntimeError("Redis down")
        return self.store.get(key)

    async def set_json(self, key: str, value: dict[str, Any], ttl_seconds: int = 600) -> None:
        if self.fail:
            raise RuntimeError("Redis down")
        self.store[key] = value

    async def invalidate_user(self, user_id: str) -> None:
        if self.fail:
            raise RuntimeError("Redis down")
        for k in [k for k in self.store if f":u:{user_id}:" in k]:
            del self.store[k]

    async def invalidate_all(self) -> None:
        if self.fail:
            raise RuntimeError("Redis down")
        self.store.clear()


@pytest.mark.asyncio
async def test_ingestion_indexes_catalog_events_handles_cancel_and_deduplicates_orders() -> None:
    uow = InMemoryRecoUoW()
    cache = InMemoryCache()
    svc = IngestionService(uow_factory=lambda: uow, embedding_port=FakeEmbedding(), cache=cache)

    published_env = {
        "message_id": "msg-1",
        "type": "catalog.event.published.v1",
        "payload": {
            "event_id": "ev-1",
            "title": "Concierto Acústico",
            "description": "Ideal para chicos",
            "category": "Infantil",
            "owner_id": "owner-1",
            "venue_city": "La Plata",
            "participants": [{"name": "Pajaritos", "role": "artista"}],
            "starts_at": (NOW + timedelta(days=3)).isoformat(),
            "status": "PUBLISHED",
        },
    }
    assert await svc.handle_envelope(published_env) is True
    assert "ev-1" in uow.events
    assert uow.events["ev-1"].embedding == (1.0, 0.0)
    assert uow.events["ev-1"].venue_city == "La Plata"

    # Compra con redelivery: debe registrarse una sola vez
    order_env = {
        "message_id": "msg-order-1",
        "type": "ticketing.order.paid.v1",
        "occurred_at": NOW.isoformat(),
        "payload": {"order_id": "ord-1", "user_id": "u-1", "event_id": "ev-1"},
    }
    assert await svc.handle_envelope(order_env) is True
    assert await svc.handle_envelope(order_env) is False
    assert len(uow.purchases) == 1
    assert uow.events["ev-1"].purchase_count == 1

    # Cancelación excluye inmediatamente el evento
    cancel_env = {
        "message_id": "msg-cancel-1",
        "type": "catalog.event.cancelled.v1",
        "payload": {"event_id": "ev-1"},
    }
    assert await svc.handle_envelope(cancel_env) is True
    assert uow.events["ev-1"].status == "CANCELLED"


@pytest.mark.asyncio
async def test_rag_discards_hallucinated_event_ids_and_enforces_motivo_limit() -> None:
    uow = InMemoryRecoUoW()
    uow.events["ev-1"] = EventProjection(
        event_id="ev-1",
        title="Show Acústico para Chicos",
        description="Plan tranqui familiar",
        category="Infantil",
        owner_id="o-1",
        venue_city="La Plata",
        starts_at=NOW + timedelta(days=4),
        status="PUBLISHED",
        embedding=(1.0, 0.0),
    )
    uow.events["ev-2"] = EventProjection(
        event_id="ev-2",
        title="Noche de Jazz",
        description="Trío en vivo",
        category="Jazz",
        owner_id="o-2",
        venue_city="CABA",
        starts_at=NOW + timedelta(days=6),
        status="PUBLISHED",
        embedding=(0.0, 1.0),
    )

    llm = FakeLLMReranker(
        output=LLMRerankOutput(
            items=(
                LLMRecommendationItem(event_id="ev-alucinado", motivo="Inventado por LLM", afinidad=0.99),
                LLMRecommendationItem(event_id="ev-1", motivo="X" * 200, afinidad=0.92),
            ),
            llm_ms=145.0,
            llm_tokens=320,
        )
    )
    svc = RecommendationService(
        uow_factory=lambda: uow,
        embedding_port=FakeEmbedding(),
        llm_reranker=llm,
        cache=InMemoryCache(),
        now_fn=lambda: NOW,
    )

    res = await svc.get_recommendations(user_id=None, query="algo tranqui para chicos", limit=3)
    assert [it.event_id for it in res.items] == ["ev-1"]
    assert res.items[0].motivo is not None
    assert len(res.items[0].motivo) <= 140
    assert res.degraded is False
    assert res.strategy == "rag_llm"
    assert res.llm_ms == 145.0
    assert res.llm_tokens == 320


@pytest.mark.asyncio
async def test_llm_failure_and_open_circuit_breaker_degrade_to_topk_without_motivo() -> None:
    uow = InMemoryRecoUoW()
    uow.events["ev-1"] = EventProjection(
        event_id="ev-1",
        title="Noche de Jazz",
        category="Jazz",
        owner_id="o-1",
        starts_at=NOW + timedelta(days=2),
        status="PUBLISHED",
        embedding=(0.0, 1.0),
        purchase_count=10,
    )

    llm = FakeLLMReranker(exc=TimeoutError("LLM timeout"))
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout_s=60.0)
    svc = RecommendationService(
        uow_factory=lambda: uow,
        embedding_port=FakeEmbedding(),
        llm_reranker=llm,
        cache=InMemoryCache(fail=True),  # Además simula Redis caído
        circuit_breaker=cb,
        now_fn=lambda: NOW,
    )

    first = await svc.get_recommendations(user_id=None, query="jazz", limit=5)
    assert first.degraded is True
    assert first.strategy == "rag_degraded"
    assert [it.event_id for it in first.items] == ["ev-1"]
    assert first.items[0].motivo is None
    assert llm.calls == 1

    # Circuit Breaker abierto: no vuelve a llamar al LLM
    second = await svc.get_recommendations(user_id=None, query="jazz", limit=5)
    assert second.degraded is True
    assert llm.calls == 1


@pytest.mark.asyncio
async def test_anonymous_without_query_returns_popular_without_invoking_llm() -> None:
    uow = InMemoryRecoUoW()
    uow.events["ev-pop"] = EventProjection(
        event_id="ev-pop",
        title="Recital Popular",
        category="Musica",
        owner_id="o-1",
        starts_at=NOW + timedelta(days=2),
        status="PUBLISHED",
        purchase_count=50,
    )
    llm = FakeLLMReranker(output=LLMRerankOutput(items=(), llm_ms=10.0, llm_tokens=10))
    svc = RecommendationService(
        uow_factory=lambda: uow,
        embedding_port=FakeEmbedding(),
        llm_reranker=llm,
        cache=InMemoryCache(),
        now_fn=lambda: NOW,
    )

    res = await svc.get_recommendations(user_id=None, query=None, limit=5)
    assert [it.event_id for it in res.items] == ["ev-pop"]
    assert res.personalized is False
    assert res.strategy == "popularity"
    assert llm.calls == 0


@pytest.mark.asyncio
async def test_preferences_opt_out_and_delete_history_invalidate_cache() -> None:
    uow = InMemoryRecoUoW()
    cache = InMemoryCache()
    uow.events["ev-jazz"] = EventProjection(
        event_id="ev-jazz",
        title="Festival Jazz",
        category="Jazz",
        owner_id="o-jazz",
        starts_at=NOW + timedelta(days=3),
        status="PUBLISHED",
        purchase_count=1,
    )
    uow.events["ev-pop"] = EventProjection(
        event_id="ev-pop",
        title="Super Show",
        category="Pop",
        owner_id="o-pop",
        starts_at=NOW + timedelta(days=3),
        status="PUBLISHED",
        purchase_count=500,
    )
    uow.purchases.append(
        UserPurchase(
            user_id="u-1",
            event_id="ev-prev",
            order_id="ord-1",
            purchased_at=NOW - timedelta(days=1),
            category="Jazz",
            owner_id="o-jazz",
        )
    )

    pref_svc = PreferenceService(uow_factory=lambda: uow, cache=cache, now_fn=lambda: NOW)
    reco_svc = RecommendationService(
        uow_factory=lambda: uow,
        embedding_port=FakeEmbedding(),
        llm_reranker=None,
        cache=cache,
        now_fn=lambda: NOW,
    )

    # Con personalización activa prioriza Jazz
    r1 = await reco_svc.get_recommendations(user_id="u-1", query=None, limit=2)
    assert r1.items[0].event_id == "ev-jazz"
    assert r1.personalized is True

    # Opt-out desactiva personalización -> devuelve populares
    pref = await pref_svc.set_personalization("u-1", False)
    assert pref.personalization_enabled is False
    r2 = await reco_svc.get_recommendations(user_id="u-1", query=None, limit=2)
    assert r2.items[0].event_id == "ev-pop"
    assert r2.personalized is False

    # Borrado de historial
    deleted = await pref_svc.delete_history("u-1")
    assert deleted == 1
    assert uow.purchases == []


@pytest.mark.asyncio
async def test_copurchase_job_computes_symmetric_scores() -> None:
    uow = InMemoryRecoUoW()
    uow.purchases = [
        UserPurchase(user_id="u-1", event_id="ev-a", order_id="o-1", purchased_at=NOW),
        UserPurchase(user_id="u-1", event_id="ev-b", order_id="o-2", purchased_at=NOW),
        UserPurchase(user_id="u-2", event_id="ev-a", order_id="o-3", purchased_at=NOW),
        UserPurchase(user_id="u-2", event_id="ev-b", order_id="o-4", purchased_at=NOW),
        UserPurchase(user_id="u-3", event_id="ev-a", order_id="o-5", purchased_at=NOW),
    ]
    job = CoPurchaseJob(uow_factory=lambda: uow, now_fn=lambda: NOW)
    count = await job.run_once()
    assert count == 2
    assert uow.copurchases["ev-a"]["ev-b"] > 0.5
    assert uow.copurchases["ev-b"]["ev-a"] > 0.5

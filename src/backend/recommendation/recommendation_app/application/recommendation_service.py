"""Caso de uso principal de recomendaciones semánticas RAG + perfil + anti-alucinación + Circuit Breaker."""

import hashlib
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from recommendation_app.application.ports import (
    EmbeddingPort,
    LLMRerankerPort,
    RecoCachePort,
    RecoUnitOfWork,
)
from recommendation_app.domain.circuit_breaker import CircuitBreaker
from recommendation_app.domain.models import (
    EventProjection,
    RecommendationItem,
    RecommendationResult,
    ScoredCandidate,
    UserPurchase,
)
from recommendation_app.domain.scoring import rank_candidates

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 600
MAX_MOTIVO_LEN = 140


def _cache_key(user_id: str | None, query: str | None, limit: int) -> str:
    clean_q = (query or "").strip().lower()
    q_hash = hashlib.sha256(clean_q.encode("utf-8")).hexdigest()[:16] if clean_q else "none"
    user_part = f"u:{user_id}" if user_id else "anon"
    return f"byteticket:reco:{user_part}:q:{q_hash}:l:{limit}"


def _serialize_result(res: RecommendationResult) -> dict[str, Any]:
    return {
        "items": [
            {
                "event_id": it.event_id,
                "title": it.title,
                "description": it.description,
                "category": it.category,
                "venue_city": it.venue_city,
                "starts_at": it.starts_at.isoformat(),
                "motivo": it.motivo,
                "afinidad": it.afinidad,
            }
            for it in res.items
        ],
        "personalized": res.personalized,
        "degraded": res.degraded,
        "strategy": res.strategy,
    }


def _deserialize_result(data: dict[str, Any]) -> RecommendationResult:
    items = tuple(
        RecommendationItem(
            event_id=str(raw["event_id"]),
            title=str(raw["title"]),
            description=str(raw.get("description") or ""),
            category=str(raw["category"]),
            venue_city=str(raw.get("venue_city") or ""),
            starts_at=datetime.fromisoformat(str(raw["starts_at"])),
            motivo=raw.get("motivo"),
            afinidad=float(raw["afinidad"]),
        )
        for raw in data.get("items", [])
    )
    return RecommendationResult(
        items=items,
        personalized=bool(data.get("personalized", False)),
        degraded=bool(data.get("degraded", False)),
        strategy=str(data.get("strategy", "popularity")),
        llm_ms=0.0,
        llm_tokens=0,
    )


def _summarize_profile(purchases: Sequence[UserPurchase]) -> str:
    if not purchases:
        return "Sin historial previo de compras."
    categories = sorted({p.category for p in purchases if p.category})
    artists = sorted({part.name for p in purchases for part in p.participants if part.name})[:5]
    parts = []
    if categories:
        parts.append(f"Categorías frecuentes: {', '.join(categories)}")
    if artists:
        parts.append(f"Artistas/participantes previos: {', '.join(artists)}")
    return "; ".join(parts) or "Usuario con compras previas."


def _to_fallback_items(candidates: Sequence[ScoredCandidate], limit: int) -> tuple[RecommendationItem, ...]:
    return tuple(
        RecommendationItem(
            event_id=c.event.event_id,
            title=c.event.title,
            description=c.event.description,
            category=c.event.category,
            venue_city=c.event.venue_city,
            starts_at=c.event.starts_at,
            motivo=None,
            afinidad=round(max(0.0, min(1.0, c.score)), 4),
        )
        for c in candidates[:limit]
    )


class RecommendationService:
    """Orquesta Hybrid Search, perfil, LLM con guardrail anti-alucinación, Circuit Breaker y caché Redis."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], RecoUnitOfWork],
        embedding_port: EmbeddingPort,
        llm_reranker: LLMRerankerPort | None = None,
        cache: RecoCachePort | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._embedding_port = embedding_port
        self._llm_reranker = llm_reranker
        self._cache = cache
        self._cb = circuit_breaker or CircuitBreaker()
        self._now_fn = now_fn

    async def get_recommendations(
        self,
        *,
        user_id: str | None,
        query: str | None = None,
        limit: int = 5,
    ) -> RecommendationResult:
        clean_query = (query or "").strip() or None
        key = _cache_key(user_id, clean_query, limit)

        cached = await self._read_cache_best_effort(key)
        if cached is not None:
            return cached

        now = self._now_fn()
        events, purchases, personalization_enabled, copurchases = await self._load_data(user_id, now)

        effective_purchases = purchases if personalization_enabled else []
        personalized = bool(user_id and personalization_enabled and effective_purchases)

        query_embedding: tuple[float, ...] = ()
        if clean_query:
            query_embedding = await self._embedding_port.embed(clean_query)

        top_k = max(limit * 2, 10)
        candidates = rank_candidates(
            events=events,
            now=now,
            purchases=effective_purchases,
            copurchase_scores=copurchases,
            query=clean_query,
            query_embedding=query_embedding,
            limit=top_k,
        )

        if not candidates:
            result = RecommendationResult(
                items=(),
                personalized=personalized,
                degraded=False,
                strategy="rag_llm" if clean_query else ("profile_affinity" if personalized else "popularity"),
            )
            await self._write_cache_best_effort(key, result)
            return result

        # Solo se invoca al LLM cuando hay consulta libre (?q=) o perfil personalizado
        should_use_llm = bool(clean_query or personalized)
        if not should_use_llm:
            result = RecommendationResult(
                items=_to_fallback_items(candidates, limit),
                personalized=False,
                degraded=False,
                strategy="popularity",
            )
            await self._write_cache_best_effort(key, result)
            return result

        result = await self._rerank_with_guardrail(
            candidates=candidates,
            query=clean_query,
            purchases=effective_purchases,
            personalized=personalized,
            limit=limit,
        )
        await self._write_cache_best_effort(key, result)
        return result

    async def _load_data(
        self, user_id: str | None, now: datetime
    ) -> tuple[list[EventProjection], list[UserPurchase], bool, dict[str, float]]:
        async with self._uow_factory() as uow:
            events = await uow.list_published_future_events(now)
            if not user_id:
                return events, [], False, {}
            pref = await uow.get_user_preference(user_id)
            enabled = True if pref is None else pref.personalization_enabled
            if not enabled:
                return events, [], False, {}
            purchases = await uow.list_user_purchases(user_id)
            copurchases = await uow.get_copurchase_scores([p.event_id for p in purchases]) if purchases else {}
            return events, purchases, True, copurchases

    async def _rerank_with_guardrail(
        self,
        *,
        candidates: Sequence[ScoredCandidate],
        query: str | None,
        purchases: Sequence[UserPurchase],
        personalized: bool,
        limit: int,
    ) -> RecommendationResult:
        fallback_strategy = "rag_degraded" if query else "profile_affinity"

        if self._llm_reranker is None or not self._llm_reranker.enabled:
            return RecommendationResult(
                items=_to_fallback_items(candidates, limit),
                personalized=personalized,
                degraded=bool(query),
                strategy=fallback_strategy,
            )

        if not self._cb.allow_request():
            return RecommendationResult(
                items=_to_fallback_items(candidates, limit),
                personalized=personalized,
                degraded=True,
                strategy="rag_degraded",
            )

        try:
            llm_out = await self._llm_reranker.rerank_and_explain(
                query=query,
                profile_summary=_summarize_profile(purchases),
                candidates=candidates,
                limit=limit,
            )
        except Exception:
            self._cb.record_failure()
            logger.warning("Fallo al invocar LLMRerankerPort; degradando a top-k", exc_info=True)
            return RecommendationResult(
                items=_to_fallback_items(candidates, limit),
                personalized=personalized,
                degraded=True,
                strategy="rag_degraded",
            )

        # Anti-alucinación: solo se aceptan event_id efectivamente devueltos por el retriever
        candidate_map = {c.event.event_id: c.event for c in candidates}
        validated: list[RecommendationItem] = []
        seen: set[str] = set()
        for item in llm_out.items:
            if item.event_id not in candidate_map or item.event_id in seen:
                continue
            seen.add(item.event_id)
            ev = candidate_map[item.event_id]
            clean_motivo = (item.motivo or "").strip()[:MAX_MOTIVO_LEN] or None
            validated.append(
                RecommendationItem(
                    event_id=ev.event_id,
                    title=ev.title,
                    description=ev.description,
                    category=ev.category,
                    venue_city=ev.venue_city,
                    starts_at=ev.starts_at,
                    motivo=clean_motivo,
                    afinidad=round(max(0.0, min(1.0, float(item.afinidad))), 4),
                )
            )
            if len(validated) >= limit:
                break

        if not validated:
            self._cb.record_failure()
            return RecommendationResult(
                items=_to_fallback_items(candidates, limit),
                personalized=personalized,
                degraded=True,
                strategy="rag_degraded",
                llm_ms=llm_out.llm_ms,
                llm_tokens=llm_out.llm_tokens,
            )

        self._cb.record_success()
        return RecommendationResult(
            items=tuple(validated),
            personalized=personalized,
            degraded=False,
            strategy="rag_llm",
            llm_ms=llm_out.llm_ms,
            llm_tokens=llm_out.llm_tokens,
        )

    async def _read_cache_best_effort(self, key: str) -> RecommendationResult | None:
        if self._cache is None:
            return None
        try:
            raw = await self._cache.get_json(key)
            return _deserialize_result(raw) if raw is not None else None
        except Exception:
            logger.warning("Redis no disponible en lectura de caché; degradando a PostgreSQL", exc_info=True)
            return None

    async def _write_cache_best_effort(self, key: str, result: RecommendationResult) -> None:
        if self._cache is None:
            return
        try:
            await self._cache.set_json(key, _serialize_result(result), ttl_seconds=CACHE_TTL_SECONDS)
        except Exception:
            logger.warning("Redis no disponible en escritura de caché", exc_info=True)

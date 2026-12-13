"""Adaptadores de re-ranking y explicación con LLM (GeminiLLMReranker y NoopLLMReranker)."""

import json
import time
from collections.abc import Sequence

import httpx
from pydantic import BaseModel, Field

from recommendation_app.application.ports import LLMRecommendationItem, LLMRerankerPort, LLMRerankOutput
from recommendation_app.domain.models import ScoredCandidate


class _LLMItemSchema(BaseModel):
    event_id: str
    motivo: str = Field(max_length=140)
    afinidad: float = Field(ge=0.0, le=1.0)


class _LLMResponseSchema(BaseModel):
    recomendaciones: list[_LLMItemSchema] = Field(default_factory=list)


class NoopLLMReranker(LLMRerankerPort):
    """Adaptador sin LLM (activo cuando GEMINI_API_KEY está vacía en local/CI)."""

    @property
    def enabled(self) -> bool:
        return False

    async def rerank_and_explain(
        self,
        *,
        query: str | None,
        profile_summary: str,
        candidates: Sequence[ScoredCandidate],
        limit: int,
    ) -> LLMRerankOutput:
        return LLMRerankOutput(items=(), llm_ms=0.0, llm_tokens=0)


class GeminiLLMReranker(LLMRerankerPort):
    """Re-ranker y explicador con Gemini (salida JSON estructurada validada con Pydantic)."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        timeout_s: float = 2.5,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_s = timeout_s

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def rerank_and_explain(
        self,
        *,
        query: str | None,
        profile_summary: str,
        candidates: Sequence[ScoredCandidate],
        limit: int,
    ) -> LLMRerankOutput:
        candidate_lines = [
            {
                "event_id": c.event.event_id,
                "title": c.event.title,
                "description": c.event.description[:200],
                "category": c.event.category,
                "venue_city": c.event.venue_city,
                "starts_at": c.event.starts_at.isoformat(),
                "participants": [p.name for p in c.event.participants[:5]],
                "retriever_score": round(c.score, 3),
            }
            for c in candidates
        ]
        prompt = (
            "Sos el recomendador de ByteTicket. Ordená hasta "
            f"{limit} eventos SOLO de la lista de candidatos provista. "
            "PROHIBIDO inventar event_id que no estén en la lista. "
            'Devolvé JSON estricto con forma {"recomendaciones": [{"event_id": str, '
            '"motivo": str (<= 140 caracteres en español), "afinidad": float (0.0 a 1.0)}]}.\n'
            f"Consulta del usuario: {query or '(sin consulta libre, usar perfil)'}\n"
            f"Perfil del usuario: {profile_summary}\n"
            f"Candidatos: {json.dumps(candidate_lines, ensure_ascii=False)}"
        )

        url = f"{self.BASE_URL}/{self._model}:generateContent"
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }

        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            resp = await client.post(url, headers={"x-goog-api-key": self._api_key}, json=body)
            resp.raise_for_status()
            data = resp.json()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        usage = data.get("usageMetadata") or {}
        tokens = int(usage.get("totalTokenCount") or 0)
        text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        parsed = _LLMResponseSchema.model_validate_json(text)
        items = tuple(
            LLMRecommendationItem(
                event_id=it.event_id,
                motivo=it.motivo[:140],
                afinidad=float(it.afinidad),
            )
            for it in parsed.recomendaciones
        )
        return LLMRerankOutput(items=items, llm_ms=elapsed_ms, llm_tokens=tokens)

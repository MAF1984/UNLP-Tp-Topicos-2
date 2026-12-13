"""Puertos (interfaces) de la capa de aplicación del servicio Recommendation (ADR 007 rev. 2)."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from recommendation_app.domain.models import EventProjection, ScoredCandidate, UserPreference, UserPurchase


@dataclass(frozen=True, slots=True)
class LLMRecommendationItem:
    event_id: str
    motivo: str
    afinidad: float


@dataclass(frozen=True, slots=True)
class LLMRerankOutput:
    items: tuple[LLMRecommendationItem, ...]
    llm_ms: float = 0.0
    llm_tokens: int = 0


class EmbeddingPort(ABC):
    @abstractmethod
    async def embed(self, text: str) -> tuple[float, ...]: ...


class LLMRerankerPort(ABC):
    @property
    @abstractmethod
    def enabled(self) -> bool: ...

    @abstractmethod
    async def rerank_and_explain(
        self,
        *,
        query: str | None,
        profile_summary: str,
        candidates: Sequence[ScoredCandidate],
        limit: int,
    ) -> LLMRerankOutput: ...


class RecoCachePort(ABC):
    @abstractmethod
    async def get_json(self, key: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def set_json(self, key: str, value: dict[str, Any], ttl_seconds: int = 600) -> None: ...

    @abstractmethod
    async def invalidate_user(self, user_id: str) -> None: ...

    @abstractmethod
    async def invalidate_all(self) -> None: ...


class TokenVerifierPort(ABC):
    @abstractmethod
    async def verify_token(self, token: str) -> dict[str, Any] | None: ...


class RecoUnitOfWork(ABC):
    @abstractmethod
    async def __aenter__(self) -> "RecoUnitOfWork": ...

    @abstractmethod
    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def record_inbox_if_new(self, message_id: str, consumer: str) -> bool: ...

    @abstractmethod
    async def upsert_event(self, event: EventProjection) -> None: ...

    @abstractmethod
    async def mark_event_cancelled(self, event_id: str) -> None: ...

    @abstractmethod
    async def get_event(self, event_id: str) -> EventProjection | None: ...

    @abstractmethod
    async def list_published_future_events(self, now: datetime) -> list[EventProjection]: ...

    @abstractmethod
    async def add_purchase(self, purchase: UserPurchase) -> None: ...

    @abstractmethod
    async def list_user_purchases(self, user_id: str) -> list[UserPurchase]: ...

    @abstractmethod
    async def list_all_purchases(self) -> list[UserPurchase]: ...

    @abstractmethod
    async def delete_user_purchases(self, user_id: str) -> int: ...

    @abstractmethod
    async def get_user_preference(self, user_id: str) -> UserPreference | None: ...

    @abstractmethod
    async def upsert_user_preference(self, pref: UserPreference) -> UserPreference: ...

    @abstractmethod
    async def get_copurchase_scores(self, event_ids: Sequence[str]) -> dict[str, float]: ...

    @abstractmethod
    async def replace_copurchases(self, pairs: list[tuple[str, str, float]], computed_at: datetime) -> None: ...

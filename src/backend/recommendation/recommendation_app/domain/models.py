"""Entidades y objetos de valor del dominio puro de Recommendation (ADR 007 rev. 2)."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Participant:
    name: str
    role: str = ""


@dataclass(frozen=True, slots=True)
class EventProjection:
    event_id: str
    title: str
    category: str
    owner_id: str
    starts_at: datetime
    status: str
    description: str = ""
    venue_city: str = ""
    participants: tuple[Participant, ...] = ()
    embedding: tuple[float, ...] = ()
    purchase_count: int = 0

    def to_embedding_text(self) -> str:
        """Construye el texto semántico indexable del evento para generar el embedding."""
        parts = [self.title, self.description, self.category, self.venue_city]
        if self.participants:
            names = ", ".join(p.name for p in self.participants if p.name)
            if names:
                parts.append(names)
        return " | ".join(p.strip() for p in parts if p and p.strip())


@dataclass(frozen=True, slots=True)
class UserPurchase:
    user_id: str
    event_id: str
    order_id: str
    purchased_at: datetime
    category: str = ""
    owner_id: str = ""
    participants: tuple[Participant, ...] = ()


@dataclass(frozen=True, slots=True)
class UserPreference:
    user_id: str
    personalization_enabled: bool
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    event: EventProjection
    score: float
    cosine_score: float = 0.0
    lexical_score: float = 0.0
    affinity_score: float = 0.0
    copurchase_score: float = 0.0
    popularity_score: float = 0.0


@dataclass(frozen=True, slots=True)
class RecommendationItem:
    event_id: str
    title: str
    category: str
    starts_at: datetime
    afinidad: float
    motivo: str | None = None
    description: str = ""
    venue_city: str = ""


@dataclass(frozen=True, slots=True)
class RecommendationResult:
    items: tuple[RecommendationItem, ...] = field(default_factory=tuple)
    personalized: bool = False
    degraded: bool = False
    strategy: str = "popularity"
    llm_ms: float = 0.0
    llm_tokens: int = 0

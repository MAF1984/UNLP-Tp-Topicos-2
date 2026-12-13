"""Motor puro de Hybrid Search, afinidad de perfil con decaimiento temporal y ranking (ADR 007 rev. 2)."""

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime

from recommendation_app.domain.models import EventProjection, ScoredCandidate, UserPurchase

HALF_LIFE_DAYS = 30.0
DECAY_LAMBDA = math.log(2.0) / HALF_LIFE_DAYS
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokenize(text: str) -> set[str]:
    if not text:
        return set()
    return set(_TOKEN_RE.findall(_normalize_text(text)))


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Similitud coseno normalizada en [0.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    raw = dot / (norm_a * norm_b)
    return max(0.0, min(1.0, raw))


def lexical_match_score(query: str, event: EventProjection) -> float:
    """Proporción de tokens de la consulta presentes en título, descripción, categoría, ciudad o participantes."""
    query_tokens = tokenize(query)
    if not query_tokens:
        return 0.0
    doc_tokens = tokenize(event.to_embedding_text())
    if not doc_tokens:
        return 0.0
    matches = sum(1 for tok in query_tokens if tok in doc_tokens)
    return matches / len(query_tokens)


def compute_profile_affinity(
    event: EventProjection,
    purchases: Sequence[UserPurchase],
    now: datetime,
) -> float:
    """Calcula afinidad en [0.0, 1.0] ponderando categoría, participantes y organizador con decaimiento 30d."""
    if not purchases:
        return 0.0

    event_cat = _normalize_text(event.category)
    event_owner = event.owner_id
    event_participants = {_normalize_text(p.name) for p in event.participants if p.name}

    total_weight = 0.0
    weighted_match = 0.0

    for purchase in purchases:
        age_days = max(0.0, (now - purchase.purchased_at).total_seconds() / 86400.0)
        decay = math.exp(-DECAY_LAMBDA * age_days)
        total_weight += decay

        match = 0.0
        if event_cat and _normalize_text(purchase.category) == event_cat:
            match += 0.50
        if event_owner and purchase.owner_id == event_owner:
            match += 0.20
        purchase_participants = {_normalize_text(p.name) for p in purchase.participants if p.name}
        if event_participants and purchase_participants and (event_participants & purchase_participants):
            match += 0.30

        weighted_match += decay * min(1.0, match)

    if total_weight == 0.0:
        return 0.0
    return max(0.0, min(1.0, weighted_match / total_weight))


def _popularity_score(purchase_count: int, max_purchases: int) -> float:
    if purchase_count <= 0 or max_purchases <= 0:
        return 0.0
    return math.log1p(purchase_count) / math.log1p(max_purchases)


def rank_candidates(
    *,
    events: Iterable[EventProjection],
    now: datetime,
    purchases: Sequence[UserPurchase] = (),
    copurchase_scores: Mapping[str, float] | None = None,
    query: str | None = None,
    query_embedding: Sequence[float] = (),
    limit: int = 10,
) -> list[ScoredCandidate]:
    """Filtra eventos elegibles y aplica Hybrid Search + perfil + co-compra + popularidad."""
    purchased_ids = {p.event_id for p in purchases}
    eligible = [
        ev
        for ev in events
        if ev.status == "PUBLISHED" and ev.starts_at > now and ev.event_id not in purchased_ids
    ]
    if not eligible:
        return []

    max_purchases = max((ev.purchase_count for ev in eligible), default=0)
    copurchase_map = copurchase_scores or {}
    clean_query = (query or "").strip()
    has_query = bool(clean_query)
    has_history = bool(purchases)

    scored: list[ScoredCandidate] = []
    for ev in eligible:
        cos = cosine_similarity(query_embedding, ev.embedding) if has_query else 0.0
        lex = lexical_match_score(clean_query, ev) if has_query else 0.0
        aff = compute_profile_affinity(ev, purchases, now) if has_history else 0.0
        cop = max(0.0, min(1.0, float(copurchase_map.get(ev.event_id, 0.0))))
        pop = _popularity_score(ev.purchase_count, max_purchases)

        if has_query:
            total = 0.50 * cos + 0.30 * lex + 0.15 * aff + 0.05 * pop
        elif has_history:
            total = 0.60 * aff + 0.30 * cop + 0.10 * pop
        else:
            total = pop

        scored.append(
            ScoredCandidate(
                event=ev,
                score=round(max(0.0, min(1.0, total)), 6),
                cosine_score=cos,
                lexical_score=lex,
                affinity_score=aff,
                copurchase_score=cop,
                popularity_score=pop,
            )
        )

    scored.sort(key=lambda c: (-c.score, -c.event.purchase_count, c.event.starts_at, c.event.event_id))
    return scored[:limit]

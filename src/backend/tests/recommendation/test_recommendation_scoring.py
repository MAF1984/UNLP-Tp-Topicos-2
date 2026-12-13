"""Tests unitarios del dominio puro de Recommendation (Hybrid Search, afinidad 30d, Circuit Breaker y pureza)."""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

from recommendation_app.domain.circuit_breaker import CircuitBreaker, CircuitState
from recommendation_app.domain.models import EventProjection, Participant, UserPurchase
from recommendation_app.domain.scoring import (
    compute_profile_affinity,
    cosine_similarity,
    lexical_match_score,
    rank_candidates,
)

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)


def _event(
    event_id: str,
    *,
    title: str = "Evento",
    description: str = "",
    category: str = "Musica",
    owner_id: str = "owner-1",
    venue_city: str = "La Plata",
    participants: tuple[Participant, ...] = (),
    starts_at: datetime | None = None,
    status: str = "PUBLISHED",
    embedding: tuple[float, ...] = (),
    purchase_count: int = 0,
) -> EventProjection:
    return EventProjection(
        event_id=event_id,
        title=title,
        description=description,
        category=category,
        owner_id=owner_id,
        venue_city=venue_city,
        participants=participants,
        starts_at=starts_at or (NOW + timedelta(days=5)),
        status=status,
        embedding=embedding,
        purchase_count=purchase_count,
    )


def test_cosine_similarity_handles_identical_orthogonal_and_empty_vectors() -> None:
    assert cosine_similarity((1.0, 0.0), (1.0, 0.0)) == 1.0
    assert cosine_similarity((1.0, 0.0), (0.0, 1.0)) == 0.0
    assert cosine_similarity((), (1.0, 0.0)) == 0.0
    assert cosine_similarity((1.0, 0.0), (1.0, 0.0, 0.0)) == 0.0


def test_lexical_match_scores_title_description_city_and_participants() -> None:
    ev = _event(
        "ev-1",
        title="Concierto Acústico Familiar",
        description="Ideal para ir con chicos en la tarde",
        venue_city="La Plata",
        participants=(Participant(name="Los Pajaritos", role="artista"),),
    )
    high = lexical_match_score("acustico chicos la plata", ev)
    low = lexical_match_score("heavy metal estadio", ev)
    assert high > 0.6
    assert low == 0.0


def test_excludes_past_cancelled_draft_and_already_purchased_events() -> None:
    events = [
        _event("ev-past", starts_at=NOW - timedelta(hours=1), purchase_count=100),
        _event("ev-cancelled", status="CANCELLED", purchase_count=100),
        _event("ev-draft", status="DRAFT", purchase_count=100),
        _event("ev-bought", purchase_count=100),
        _event("ev-valid", purchase_count=10),
    ]
    purchases = [
        UserPurchase(
            user_id="u-1",
            event_id="ev-bought",
            order_id="ord-1",
            purchased_at=NOW - timedelta(days=2),
            category="Musica",
            owner_id="owner-1",
        )
    ]

    ranked = rank_candidates(events=events, now=NOW, purchases=purchases, limit=10)
    assert [c.event.event_id for c in ranked] == ["ev-valid"]


def test_profile_affinity_decays_over_30_days_and_prioritizes_recent_category_artist_owner() -> None:
    recent_purchase = UserPurchase(
        user_id="u-1",
        event_id="ev-old-jazz",
        order_id="ord-1",
        purchased_at=NOW - timedelta(days=2),
        category="Jazz",
        owner_id="owner-jazz",
        participants=(Participant(name="Miles", role="artista"),),
    )
    stale_purchase = UserPurchase(
        user_id="u-1",
        event_id="ev-old-rock",
        order_id="ord-2",
        purchased_at=NOW - timedelta(days=90),
        category="Rock",
        owner_id="owner-rock",
    )

    jazz_ev = _event(
        "ev-jazz",
        category="Jazz",
        owner_id="owner-jazz",
        participants=(Participant(name="Miles", role="artista"),),
    )
    rock_ev = _event("ev-rock", category="Rock", owner_id="owner-rock")

    jazz_score = compute_profile_affinity(jazz_ev, [recent_purchase, stale_purchase], NOW)
    rock_score = compute_profile_affinity(rock_ev, [recent_purchase, stale_purchase], NOW)
    assert jazz_score > rock_score
    assert 0.0 <= rock_score <= 1.0
    assert 0.0 <= jazz_score <= 1.0


def test_rank_candidates_combines_affinity_and_copurchase_without_query() -> None:
    purchases = [
        UserPurchase(
            user_id="u-1",
            event_id="ev-bought",
            order_id="ord-1",
            purchased_at=NOW - timedelta(days=1),
            category="Teatro",
            owner_id="owner-t",
        )
    ]
    ev_copurchased = _event("ev-co", category="Teatro", owner_id="owner-t", purchase_count=5)
    ev_popular_other = _event("ev-pop", category="Deportes", owner_id="owner-d", purchase_count=500)

    ranked = rank_candidates(
        events=[ev_popular_other, ev_copurchased],
        now=NOW,
        purchases=purchases,
        copurchase_scores={"ev-co": 0.9},
        limit=5,
    )
    assert [c.event.event_id for c in ranked] == ["ev-co", "ev-pop"]
    assert ranked[0].score > ranked[1].score


def test_rank_candidates_falls_back_to_popularity_for_cold_start() -> None:
    ev_low = _event("ev-low", purchase_count=3)
    ev_high = _event("ev-high", purchase_count=120)
    ev_mid = _event("ev-mid", purchase_count=45)

    ranked = rank_candidates(events=[ev_low, ev_high, ev_mid], now=NOW, purchases=[], limit=2)
    assert [c.event.event_id for c in ranked] == ["ev-high", "ev-mid"]


def test_rank_candidates_hybrid_search_with_query_uses_embedding_and_lexical() -> None:
    ev_kids = _event(
        "ev-kids",
        title="Show Acústico para Chicos",
        description="Música tranquila familiar",
        category="Infantil",
        embedding=(1.0, 0.0),
        purchase_count=2,
    )
    ev_rock = _event(
        "ev-rock",
        title="Festival Metal Nocturno",
        description="Recital de rock pesado",
        category="Rock",
        embedding=(0.0, 1.0),
        purchase_count=500,
    )

    ranked = rank_candidates(
        events=[ev_rock, ev_kids],
        now=NOW,
        query="acustico chicos",
        query_embedding=(0.95, 0.05),
        limit=2,
    )
    assert ranked[0].event.event_id == "ev-kids"
    assert ranked[0].score > ranked[1].score


def test_circuit_breaker_transitions_closed_open_half_open_closed() -> None:
    t = 100.0
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_s=30.0, clock=lambda: t)

    assert cb.state == CircuitState.CLOSED
    assert cb.allow_request() is True

    cb.record_failure()
    assert cb.state == CircuitState.CLOSED
    cb.record_failure()
    assert cb.state == CircuitState.OPEN
    assert cb.allow_request() is False

    # Tras el cooldown pasa a HALF_OPEN y permite una sonda
    t += 31.0
    assert cb.allow_request() is True
    assert cb.state == CircuitState.HALF_OPEN

    # Si la sonda falla, vuelve a OPEN
    cb.record_failure()
    assert cb.state == CircuitState.OPEN
    assert cb.allow_request() is False

    # Nuevo cooldown + éxito -> CLOSED
    t += 31.0
    assert cb.allow_request() is True
    cb.record_success()
    assert cb.state == CircuitState.CLOSED


def test_domain_purity_has_no_framework_imports() -> None:
    forbidden = {"fastapi", "starlette", "sqlalchemy", "sqlmodel", "httpx", "jwt", "asyncpg", "aio_pika", "redis"}
    domain_dir = Path(__file__).resolve().parents[2] / "recommendation" / "recommendation_app" / "domain"
    for py_file in domain_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{py_file.name} importa {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py_file.name} importa {node.module}"

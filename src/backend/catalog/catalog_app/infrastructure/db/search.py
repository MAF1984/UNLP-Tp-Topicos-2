"""Adaptador PostgreSQL del puerto de búsqueda: FTS con pesos + trigramas (ADR 006 rev. 3, design D3).

Las extensiones `pg_trgm` y `unaccent` viven en el schema `catalog` (el rol de runtime no accede a `public`), así que
los operadores se califican con `OPERATOR(catalog.…)` y las funciones con `catalog.`.
"""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from catalog_app.application.search import (
    SearchCriteria,
    SearchHit,
    SearchPage,
    SearchPort,
    SearchSort,
)
from catalog_app.domain.entities import EventStatus
from catalog_app.infrastructure.db.models import EventModel, InventorySectionModel
from catalog_app.infrastructure.db.repositories import _to_event

# Pesos de ts_rank_cd en el orden {D, C, B, A}: título 1.0, participantes 0.4, categoría y sede 0.2, descripción 0.1.
RANK_WEIGHTS = "{0.1, 0.2, 0.4, 1.0}"
# Umbral de similitud de palabra (trigramas) para tolerar typos; calibrado con los tests de typos.
TYPO_SIMILARITY_THRESHOLD = 0.5
# Fracción de la similitud del título que se suma al puntaje de texto completo.
TITLE_SIMILARITY_FACTOR = 0.3

_events = EventModel.__table__
_vector = sa.column("search_vector", postgresql.TSVECTOR, _selectable=_events)
_participants = sa.column("search_participants", sa.Text, _selectable=_events)
_WORD_SIMILAR = "OPERATOR(catalog.<%)"


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class PostgresEventSearch(SearchPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def search(self, criteria: SearchCriteria, *, now: datetime) -> SearchPage:
        conditions = [EventModel.status == EventStatus.PUBLISHED.value, EventModel.ends_at >= now]
        if criteria.category:
            conditions.append(func.lower(func.btrim(EventModel.category)) == criteria.category)
        if criteria.city:
            conditions.append(func.lower(func.btrim(EventModel.venue_city)) == criteria.city)
        if criteria.starts_from is not None:
            conditions.append(EventModel.starts_at >= criteria.starts_from)
        if criteria.starts_to is not None:
            conditions.append(EventModel.starts_at <= criteria.starts_to)
        if criteria.organizer is not None:
            conditions.append(EventModel.owner_id == criteria.organizer)
        if criteria.participant:
            conditions.append(_participant_contains(criteria.participant))
        if criteria.min_price_cents is not None or criteria.max_price_cents is not None:
            conditions.append(_price_range_exists(criteria.min_price_cents, criteria.max_price_cents))

        price_from = (
            select(func.min(InventorySectionModel.price_cents))
            .where(InventorySectionModel.event_id == EventModel.id)
            .scalar_subquery()
        )
        columns: list = [EventModel, price_from.label("price_from_cents")]
        order_by: list = []

        if criteria.q:
            query = func.websearch_to_tsquery(sa.literal_column("'catalog.search_es'::regconfig"), criteria.q)
            title = func.catalog.f_unaccent(func.lower(EventModel.title))
            typo = sa.literal(criteria.q, sa.Text).op(_WORD_SIMILAR)(title)
            full_text = _vector.op("@@")(query)
            conditions.append(sa.or_(full_text, typo))
            score = func.ts_rank_cd(
                sa.literal_column(f"'{RANK_WEIGHTS}'::float4[]"), _vector, query
            ) + TITLE_SIMILARITY_FACTOR * func.catalog.word_similarity(
                func.catalog.f_unaccent(sa.literal(criteria.q, sa.Text)), title
            )
            columns.append(score.label("score"))
            if criteria.sort is SearchSort.RELEVANCE:
                order_by += [sa.case((full_text, 0), else_=1), score.desc()]
        else:
            columns.append(sa.null().label("score"))
        order_by += [EventModel.starts_at.asc(), EventModel.id.asc()]

        # el umbral aplica a la transacción en curso (is_local = true); el operador <% lo lee de este parámetro
        await self._session.execute(
            select(func.set_config("pg_trgm.word_similarity_threshold", str(TYPO_SIMILARITY_THRESHOLD), True))
        )
        total = int(
            (await self._session.execute(select(func.count()).select_from(EventModel).where(*conditions))).scalar_one()
        )
        stmt = (
            select(*columns)
            .where(*conditions)
            .order_by(*order_by)
            .offset((criteria.page - 1) * criteria.page_size)
            .limit(criteria.page_size)
        )
        rows = (await self._session.execute(stmt)).all()
        items = [
            SearchHit(
                event=_to_event(row[0]),
                price_from_cents=row.price_from_cents,
                score=float(row.score) if row.score is not None else None,
            )
            for row in rows
        ]
        return SearchPage(items=items, total=total)


def _participant_contains(participant: str) -> sa.ColumnElement[bool]:
    """Contención sobre `search_participants` (minúsculas y sin acentos), con comodines de LIKE escapados."""
    needle = func.catalog.f_unaccent(sa.literal(_like_escape(participant), sa.Text))
    return _participants.like("%" + needle + "%", escape="\\")


def _price_range_exists(minimum: int | None, maximum: int | None) -> sa.ColumnElement[bool]:
    section = select(sa.literal(1)).where(InventorySectionModel.event_id == EventModel.id)
    if minimum is not None:
        section = section.where(InventorySectionModel.price_cents >= minimum)
    if maximum is not None:
        section = section.where(InventorySectionModel.price_cents <= maximum)
    return section.exists()

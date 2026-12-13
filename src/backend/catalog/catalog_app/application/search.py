"""Búsqueda multicriterio de eventos publicados (ADR 006 rev. 3): puerto, criterios y servicio.

El servicio normaliza y valida los parámetros; el adaptador (PostgreSQL FTS hoy, OpenSearch mañana) los resuelve.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from catalog_app.domain.entities import Event
from catalog_app.domain.exceptions import ValidationError

MAX_QUERY_LENGTH = 100
MAX_PAGE_SIZE = 100


class SearchSort(StrEnum):
    RELEVANCE = "relevance"
    DATE = "date"


@dataclass(frozen=True)
class SearchCriteria:
    """Parámetros ya normalizados; `sort` es el orden efectivo (nunca `RELEVANCE` sin `q`)."""

    q: str | None
    category: str | None
    city: str | None
    starts_from: datetime | None
    starts_to: datetime | None
    min_price_cents: int | None
    max_price_cents: int | None
    organizer: UUID | None
    participant: str | None
    sort: SearchSort
    page: int
    page_size: int


@dataclass(frozen=True)
class SearchHit:
    event: Event
    price_from_cents: int | None
    score: float | None


@dataclass(frozen=True)
class SearchPage:
    items: list[SearchHit]
    total: int


class SearchPort(ABC):
    @abstractmethod
    async def search(self, criteria: SearchCriteria, *, now: datetime) -> SearchPage:
        """Eventos `PUBLISHED` con `ends_at >= now` que cumplen todos los criterios, ya ordenados y paginados."""


def _normalize(value: str | None) -> str | None:
    """Minúsculas y espacios colapsados; un texto vacío equivale a no filtrar."""
    if value is None:
        return None
    collapsed = " ".join(value.lower().split())
    return collapsed or None


class EventSearchService:
    def __init__(self, *, search_port: SearchPort) -> None:
        self._search_port = search_port

    async def search(
        self,
        *,
        q: str | None = None,
        category: str | None = None,
        city: str | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
        min_price_cents: int | None = None,
        max_price_cents: int | None = None,
        organizer: UUID | None = None,
        participant: str | None = None,
        sort: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchPage:
        text = _normalize(q)
        if text is not None and len(text) > MAX_QUERY_LENGTH:
            raise ValidationError(f"q no puede superar los {MAX_QUERY_LENGTH} caracteres.")
        if page < 1 or page_size < 1 or page_size > MAX_PAGE_SIZE:
            raise ValidationError(f"Parámetros de paginación inválidos (page >= 1, page_size 1..{MAX_PAGE_SIZE}).")
        if starts_from is not None and starts_to is not None and starts_from > starts_to:
            raise ValidationError("from no puede ser posterior a to.")
        for name, value in (("min_price_cents", min_price_cents), ("max_price_cents", max_price_cents)):
            if value is not None and value < 0:
                raise ValidationError(f"{name} no puede ser negativo.")
        if min_price_cents is not None and max_price_cents is not None and min_price_cents > max_price_cents:
            raise ValidationError("min_price_cents no puede superar a max_price_cents.")

        requested = _parse_sort(sort)
        effective = SearchSort.RELEVANCE if text and requested is not SearchSort.DATE else SearchSort.DATE

        criteria = SearchCriteria(
            q=text,
            category=_normalize(category),
            city=_normalize(city),
            starts_from=starts_from,
            starts_to=starts_to,
            min_price_cents=min_price_cents,
            max_price_cents=max_price_cents,
            organizer=organizer,
            participant=_normalize(participant),
            sort=effective,
            page=page,
            page_size=page_size,
        )
        return await self._search_port.search(criteria, now=datetime.now(UTC))


def _parse_sort(sort: str | None) -> SearchSort | None:
    if sort is None:
        return None
    try:
        return SearchSort(sort)
    except ValueError:
        raise ValidationError("sort debe ser 'relevance' o 'date'.") from None

"""Claves de la caché de lectura de Catalog (design D3). Los nombres son contrato con el consumidor de invalidación."""

import hashlib
from uuid import UUID

from catalog_app.application.search import SearchCriteria

LIST_NAMESPACE_KEY = "catalog:list:ns"


def event_detail_key(event_id: UUID | str) -> str:
    return f"catalog:event:{event_id}"


def event_generation_key(event_id: UUID | str) -> str:
    """Contador que sube con cada invalidación del detalle; guarda la escritura condicional de la carga."""
    return f"catalog:event:{event_id}:gen"


def seats_generation_key(event_id: UUID | str) -> str:
    """Contador que solo sube con `catalog.event.cancelled.v1`: deja inalcanzables todas las grillas del evento."""
    return f"catalog:event:{event_id}:seats-gen"


def seat_grid_key(event_id: UUID | str, seats_generation: int, section_id: UUID | str) -> str:
    return f"catalog:seats:{event_id}:{seats_generation}:{section_id}"


def event_list_key(namespace: int, category: str | None, city: str | None, page: int, page_size: int) -> str:
    """Una entrada por combinación de filtros y paginación; los filtros van en un hash para acotar el largo."""
    filters = hashlib.sha256(f"{category or ''}\x00{city or ''}".encode()).hexdigest()[:16]
    return f"catalog:list:{namespace}:{filters}:{page}:{page_size}"


def event_search_key(namespace: int, criteria: SearchCriteria) -> str:
    """Una entrada por búsqueda canónica y página. Comparte el namespace de los listados: los eventos `published`,
    `updated` y `cancelled` la dejan obsoleta. El texto libre y las fechas van en el hash para acotar el largo."""
    canonical = "\x00".join(
        str(part)
        for part in (
            criteria.q, criteria.category, criteria.city,
            criteria.starts_from.isoformat() if criteria.starts_from else None,
            criteria.starts_to.isoformat() if criteria.starts_to else None,
            criteria.min_price_cents, criteria.max_price_cents, criteria.organizer, criteria.participant,
            criteria.sort.value,
        )
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return f"catalog:search:{namespace}:{digest}:{criteria.page}:{criteria.page_size}"

"""Claves de la caché de lectura de Catalog (design D3). Los nombres son contrato con el consumidor de invalidación."""

import hashlib
from uuid import UUID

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

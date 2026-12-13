"""Claves de la caché de disponibilidad de Ticketing (design D3). Prefijo propio dentro del `redis-cache` compartido."""

from uuid import UUID


def availability_key(event_id: UUID | str, include_seats: bool) -> str:
    """Una entrada por variante: con y sin `include=seats` se guardan por separado."""
    return f"ticketing:availability:{event_id}:{'seats' if include_seats else 'plain'}"


def availability_keys(event_id: UUID | str) -> list[str]:
    return [availability_key(event_id, True), availability_key(event_id, False)]

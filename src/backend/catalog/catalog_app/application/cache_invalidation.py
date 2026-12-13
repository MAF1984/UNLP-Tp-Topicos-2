"""Invalidación de la caché de lectura con los eventos de Catalog (design D6, spec catalog-cache-invalidation)."""

import logging
from uuid import UUID

from catalog_app.application import cache_keys
from catalog_app.application.cache_ports import Bump, CacheObserver, CachePort

logger = logging.getLogger("catalog.cache")

PUBLISHED = "catalog.event.published.v1"
UPDATED = "catalog.event.updated.v1"
CANCELLED = "catalog.event.cancelled.v1"
CAPACITY_CHANGED = "catalog.section.capacity_changed.v1"

GENERATION_TTL_S = 3600  # mayor que el TTL más largo de una entrada (la grilla: 10 min + gracia)


class InvalidCacheEvent(Exception):
    """El mensaje no trae un `event_id` válido: sigue el camino de reintento y DLQ."""


class CacheInvalidationHandler:
    """Aplica cada evento de Catalog a la caché. Borrar y subir un contador son idempotentes: no usa inbox.

    - published / updated / cancelled: borra el detalle del evento y sube la versión del namespace de listados.
    - capacity_changed: borra el detalle (las secciones cambian) y no toca los listados.
    - cancelled además deja inalcanzables las grillas de asientos del evento (contador `seats-gen`)."""

    def __init__(self, cache: CachePort, observer: CacheObserver | None = None):
        self._cache = cache
        self._observer = observer or CacheObserver()

    async def handle(self, envelope: dict) -> None:
        event_type = envelope.get("type")
        if event_type not in (PUBLISHED, UPDATED, CANCELLED, CAPACITY_CHANGED):
            logger.warning("Evento de Catalog sin efecto en la caché ignorado: %s", event_type)
            return
        event_id = self._event_id(envelope)

        delete = [cache_keys.event_detail_key(event_id)]
        bump = [Bump(cache_keys.event_generation_key(event_id), GENERATION_TTL_S)]
        caches = ["event_detail"]
        if event_type != CAPACITY_CHANGED:
            bump.append(Bump(cache_keys.LIST_NAMESPACE_KEY))
            caches.append("event_list")
        if event_type == CANCELLED:
            bump.append(Bump(cache_keys.seats_generation_key(event_id), GENERATION_TTL_S))
            caches.append("seat_grid")

        # atómico (MULTI/EXEC); si falla, el consumidor reintenta con backoff
        await self._cache.invalidate(delete=delete, bump=bump)
        for cache in caches:
            self._observer.invalidated(cache, event_type)

    @staticmethod
    def _event_id(envelope: dict) -> UUID:
        payload = envelope.get("payload")
        try:
            return UUID(str(payload["event_id"]))
        except (TypeError, KeyError, ValueError) as error:
            raise InvalidCacheEvent("el mensaje no trae un event_id válido") from error

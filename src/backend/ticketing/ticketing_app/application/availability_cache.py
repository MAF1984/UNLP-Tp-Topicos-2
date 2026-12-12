import uuid

from ticketing_app.application import cache_keys
from ticketing_app.application.cache_ports import CacheObserver, CachePort


class AvailabilityCacheInvalidator:
    """Borra de la caché la disponibilidad de un evento cuando cambia su proyección de Catalog (design D7).

    Los cambios por holds y ventas no pasan por acá: se reflejan por TTL (≤ 5 s); la disponibilidad es informativa."""

    def __init__(self, cache: CachePort, observer: CacheObserver | None = None):
        self._cache = cache
        self._observer = observer or CacheObserver()

    async def invalidate(self, event_id: uuid.UUID, event_type: str) -> None:
        await self._cache.invalidate(delete=cache_keys.availability_keys(event_id))
        self._observer.invalidated("availability", event_type)

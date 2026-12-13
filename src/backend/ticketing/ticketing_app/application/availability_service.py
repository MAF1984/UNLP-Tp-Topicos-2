import json
import uuid

from ticketing_app.application import cache_keys
from ticketing_app.application.cache_ports import CacheOutcome, Loaded, ReadResult
from ticketing_app.application.ports import AvailabilityReader, Clock, EventAvailability
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.application.views import availability_view
from ticketing_app.domain.errors import EventNotFound


class AvailabilityService:
    """Disponibilidad informativa por evento (D10): evalúa `held_until` contra el reloj y no consulta a Catalog.

    Con una caché configurada (ADR 004) sirve la respuesta de hasta `ttl_s` segundos de antigüedad; el camino de
    compra no pasa por acá."""

    def __init__(
        self,
        reader: AvailabilityReader,
        clock: Clock,
        read_through: ReadThrough | None = None,
        *,
        ttl_s: float = 5,
        grace_s: float = 0,
    ):
        self._reader = reader
        self._clock = clock
        self._read_through = read_through
        self._ttl_s = ttl_s
        self._grace_s = grace_s

    async def get(self, event_id: uuid.UUID, include_seats: bool = False) -> EventAvailability:
        availability = await self._reader.get_availability(event_id, self._clock.now(), include_seats)
        if availability is None:
            raise EventNotFound()
        return availability

    async def get_cached(self, event_id: uuid.UUID, include_seats: bool = False) -> ReadResult:
        """El cuerpo JSON de la respuesta y cómo se resolvió (`HIT`, `MISS`, `STALE`, `BYPASS`). Un 404 no se guarda."""

        async def load() -> Loaded:
            return Loaded(json.dumps(availability_view(await self.get(event_id, include_seats))))

        if self._read_through is None:
            return ReadResult((await load()).value, CacheOutcome.BYPASS)
        return await self._read_through.get(
            cache_keys.availability_key(event_id, include_seats),
            load,
            ttl_s=self._ttl_s,
            grace_s=self._grace_s,
            name="availability",
        )

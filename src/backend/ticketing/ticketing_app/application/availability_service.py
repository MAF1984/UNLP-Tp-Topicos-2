import uuid

from ticketing_app.application.ports import AvailabilityReader, Clock, EventAvailability
from ticketing_app.domain.errors import EventNotFound


class AvailabilityService:
    """Disponibilidad informativa por evento (D10): evalúa `held_until` contra el reloj y no consulta a Catalog."""

    def __init__(self, reader: AvailabilityReader, clock: Clock):
        self._reader = reader
        self._clock = clock

    async def get(self, event_id: uuid.UUID, include_seats: bool = False) -> EventAvailability:
        availability = await self._reader.get_availability(event_id, self._clock.now(), include_seats)
        if availability is None:
            raise EventNotFound()
        return availability

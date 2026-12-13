"""Manejadores idempotentes de los eventos que consume el Waiting Room (Catalog y Ticketing)."""

from datetime import datetime

from waiting_room_app.application.ports import EventDirectory, QueueStore
from waiting_room_app.domain.models import EventInfo

_CATALOG_STATUS = {
    "catalog.event.published.v1": "PUBLISHED",
    "catalog.event.updated.v1": None,  # el estado viaja en el payload
    "catalog.event.cancelled.v1": "CANCELLED",
}
_ORDER_EVENTS = frozenset({"ticketing.order.paid.v1", "ticketing.order.failed.v1"})


def _occurred_ms(envelope: dict) -> int:
    raw = envelope.get("occurred_at")
    return int(datetime.fromisoformat(raw).timestamp() * 1000) if raw else 0


class CatalogEventsHandler:
    """Proyecta `requires_queue` y el estado del evento; un mensaje más viejo no pisa a uno más nuevo."""

    def __init__(self, directory: EventDirectory) -> None:
        self._directory = directory

    async def handle(self, envelope: dict) -> bool:
        event_type = envelope.get("type")
        if event_type not in _CATALOG_STATUS:
            return False
        payload = envelope.get("payload") or {}
        event_id = payload.get("event_id")
        if not event_id:
            return False
        status = _CATALOG_STATUS[event_type] or payload.get("status", "PUBLISHED")
        info = EventInfo(
            event_id=str(event_id),
            requires_queue=bool(payload.get("requires_queue", False)) and status == "PUBLISHED",
            status=status,
            version_ms=_occurred_ms(envelope),
        )
        return await self._directory.upsert(info)


class OrderEventsHandler:
    """`order.paid` y `order.failed` liberan el cupo de checkout del usuario en ese evento."""

    def __init__(self, store: QueueStore) -> None:
        self._store = store

    async def handle(self, envelope: dict) -> bool:
        if envelope.get("type") not in _ORDER_EVENTS:
            return False
        payload = envelope.get("payload") or {}
        user_id, event_id = payload.get("user_id"), payload.get("event_id")
        if not user_id or not event_id:
            return False
        return await self._store.release(str(event_id), str(user_id))

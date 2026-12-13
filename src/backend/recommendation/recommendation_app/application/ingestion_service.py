"""Consumidor idempotente de eventos de Catalog y Ticketing e indexación vectorial en reco."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from recommendation_app.application.ports import EmbeddingPort, RecoCachePort, RecoUnitOfWork
from recommendation_app.domain.models import EventProjection, Participant, UserPurchase

logger = logging.getLogger(__name__)

CONSUMER_NAME = "recommendation-service"
CATALOG_UPSERT_TYPES = {"catalog.event.published.v1", "catalog.event.updated.v1"}
CATALOG_CANCEL_TYPE = "catalog.event.cancelled.v1"
ORDER_PAID_TYPE = "ticketing.order.paid.v1"


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _parse_participants(raw: Any) -> tuple[Participant, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[Participant] = []
    for item in raw:
        if isinstance(item, dict) and item.get("name"):
            result.append(Participant(name=str(item["name"]), role=str(item.get("role") or "")))
    return tuple(result)


class IngestionService:
    """Procesa envelopes de RabbitMQ con idempotencia Inbox (message_id, consumer)."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], RecoUnitOfWork],
        embedding_port: EmbeddingPort,
        cache: RecoCachePort | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._embedding_port = embedding_port
        self._cache = cache

    async def handle_envelope(self, envelope: dict[str, Any]) -> bool:
        """Retorna True si el mensaje fue procesado; False si era duplicado o irrelevante."""
        message_id = str(envelope.get("message_id") or "").strip()
        event_type = str(envelope.get("type") or "").strip()
        payload = envelope.get("payload") or {}

        if not message_id or not isinstance(payload, dict):
            return False

        if event_type not in (*CATALOG_UPSERT_TYPES, CATALOG_CANCEL_TYPE, ORDER_PAID_TYPE):
            return False

        invalidate_all = False
        invalidate_user_id: str | None = None

        async with self._uow_factory() as uow:
            is_new = await uow.record_inbox_if_new(message_id, CONSUMER_NAME)
            if not is_new:
                return False

            if event_type in CATALOG_UPSERT_TYPES:
                await self._handle_catalog_upsert(uow, payload)
                invalidate_all = True
            elif event_type == CATALOG_CANCEL_TYPE:
                event_id = str(payload.get("event_id") or "").strip()
                if event_id:
                    await uow.mark_event_cancelled(event_id)
                    invalidate_all = True
            elif event_type == ORDER_PAID_TYPE:
                invalidate_user_id = await self._handle_order_paid(uow, envelope, payload)

            await uow.commit()

        await self._invalidate_cache_best_effort(invalidate_all=invalidate_all, user_id=invalidate_user_id)
        return True

    async def _handle_catalog_upsert(self, uow: RecoUnitOfWork, payload: dict[str, Any]) -> None:
        event_id = str(payload.get("event_id") or "").strip()
        if not event_id:
            return
        projection = EventProjection(
            event_id=event_id,
            title=str(payload.get("title") or "").strip(),
            description=str(payload.get("description") or "").strip(),
            category=str(payload.get("category") or "").strip(),
            owner_id=str(payload.get("owner_id") or "").strip(),
            venue_city=str(payload.get("venue_city") or "").strip(),
            participants=_parse_participants(payload.get("participants")),
            starts_at=_parse_dt(payload.get("starts_at")),
            status=str(payload.get("status") or "PUBLISHED").upper(),
        )
        embedding = await self._embedding_port.embed(projection.to_embedding_text())
        enriched = EventProjection(
            event_id=projection.event_id,
            title=projection.title,
            description=projection.description,
            category=projection.category,
            owner_id=projection.owner_id,
            venue_city=projection.venue_city,
            participants=projection.participants,
            starts_at=projection.starts_at,
            status=projection.status,
            embedding=embedding,
        )
        await uow.upsert_event(enriched)

    async def _handle_order_paid(
        self,
        uow: RecoUnitOfWork,
        envelope: dict[str, Any],
        payload: dict[str, Any],
    ) -> str | None:
        user_id = str(payload.get("user_id") or "").strip()
        event_id = str(payload.get("event_id") or "").strip()
        order_id = str(payload.get("order_id") or "").strip()
        if not user_id or not event_id or not order_id:
            return None

        event = await uow.get_event(event_id)
        purchase = UserPurchase(
            user_id=user_id,
            event_id=event_id,
            order_id=order_id,
            purchased_at=_parse_dt(envelope.get("occurred_at")),
            category=event.category if event else "",
            owner_id=event.owner_id if event else "",
            participants=event.participants if event else (),
        )
        await uow.add_purchase(purchase)
        return user_id

    async def _invalidate_cache_best_effort(self, *, invalidate_all: bool, user_id: str | None) -> None:
        if self._cache is None:
            return
        try:
            if invalidate_all:
                await self._cache.invalidate_all()
            elif user_id:
                await self._cache.invalidate_user(user_id)
        except Exception:
            logger.warning("No se pudo invalidar caché Redis tras ingesta", exc_info=True)

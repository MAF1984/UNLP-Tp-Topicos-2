"""Caso de uso de privacidad, opt-out y borrado de historial de recomendaciones."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from recommendation_app.application.ports import RecoCachePort, RecoUnitOfWork
from recommendation_app.domain.models import UserPreference

logger = logging.getLogger(__name__)


class PreferenceService:
    def __init__(
        self,
        *,
        uow_factory: Callable[[], RecoUnitOfWork],
        cache: RecoCachePort | None = None,
        now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._cache = cache
        self._now_fn = now_fn

    async def get_preferences(self, user_id: str) -> UserPreference:
        async with self._uow_factory() as uow:
            pref = await uow.get_user_preference(user_id)
            if pref is not None:
                return pref
        return UserPreference(user_id=user_id, personalization_enabled=True, updated_at=self._now_fn())

    async def set_personalization(self, user_id: str, enabled: bool) -> UserPreference:
        pref = UserPreference(user_id=user_id, personalization_enabled=enabled, updated_at=self._now_fn())
        async with self._uow_factory() as uow:
            saved = await uow.upsert_user_preference(pref)
            await uow.commit()
        await self._invalidate_user_cache(user_id)
        return saved

    async def delete_history(self, user_id: str) -> int:
        async with self._uow_factory() as uow:
            deleted = await uow.delete_user_purchases(user_id)
            await uow.commit()
        await self._invalidate_user_cache(user_id)
        return deleted

    async def _invalidate_user_cache(self, user_id: str) -> None:
        if self._cache is None:
            return
        try:
            await self._cache.invalidate_user(user_id)
        except Exception:
            logger.warning("No se pudo invalidar caché del usuario %s", user_id, exc_info=True)

"""Job periódico de cálculo de co-compra ("quienes compraron X también compraron Y")."""

import math
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime

from recommendation_app.application.ports import RecoUnitOfWork


class CoPurchaseJob:
    """Calcula similitud coseno de co-ocurrencia entre eventos comprados por los mismos usuarios."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], RecoUnitOfWork],
        now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._now_fn = now_fn

    async def run_once(self) -> int:
        async with self._uow_factory() as uow:
            purchases = await uow.list_all_purchases()
            user_events: dict[str, set[str]] = defaultdict(set)
            event_users: dict[str, set[str]] = defaultdict(set)

            for p in purchases:
                user_events[p.user_id].add(p.event_id)
                event_users[p.event_id].add(p.user_id)

            pair_counts: dict[tuple[str, str], int] = defaultdict(int)
            for ev_ids in user_events.values():
                ordered = sorted(ev_ids)
                for idx, ev_a in enumerate(ordered):
                    for ev_b in ordered[idx + 1 :]:
                        pair_counts[(ev_a, ev_b)] += 1

            pairs: list[tuple[str, str, float]] = []
            for (ev_a, ev_b), both in pair_counts.items():
                denom = math.sqrt(len(event_users[ev_a]) * len(event_users[ev_b]))
                if denom <= 0:
                    continue
                score = round(min(1.0, both / denom), 4)
                pairs.append((ev_a, ev_b, score))
                pairs.append((ev_b, ev_a, score))

            await uow.replace_copurchases(pairs, self._now_fn())
            await uow.commit()
            return len(pairs)

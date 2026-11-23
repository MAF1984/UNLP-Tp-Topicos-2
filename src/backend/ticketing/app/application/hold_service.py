import uuid
from collections.abc import Callable, Sequence

from app.application.ports import Clock, IdempotencyRequest, UnitOfWork
from app.application.views import hold_view
from app.domain.errors import HoldNotFound, InvalidTransition, StaleVersion
from app.domain.hold import Hold, HoldStatus
from app.domain.identity import Identity
from app.domain.ids import HoldId, SeatId, UserId, ZoneId


class HoldService:
    """Casos de uso de holds: crear, liberar y expirar (D5, D12).

    No distingue asientos de zonas: itera las `InventoryStrategy` del UnitOfWork y cada una atiende su parte.
    """

    def __init__(self, uow_factory: Callable[[], UnitOfWork], clock: Clock):
        self._uow_factory = uow_factory
        self._clock = clock

    async def create_hold(
        self,
        identity: Identity,
        *,
        event_id: uuid.UUID,
        seat_ids: Sequence[SeatId],
        zones: Sequence[tuple[ZoneId, int]],
        idempotency: IdempotencyRequest | None = None,
    ) -> Hold:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            # Copia del precio vigente del catálogo: el total del hold sale de acá en adelante (D4).
            quotes = [await strategy.quote(event_id, seat_ids, zones) for strategy in uow.inventory]
            currencies = {q.currency for q in quotes if q.unit_prices}
            if len(currencies) > 1:
                raise ValueError("El pedido mezcla monedas distintas")
            unit_prices = {line: price for q in quotes for line, price in q.unit_prices.items()}
            # Los límites se validan antes de reservar: LimitExceeded no toca el inventario.
            hold = Hold.create(
                HoldId.new(), UserId.parse(identity.user_id), event_id, tuple(seat_ids), tuple(zones), now=now,
                unit_prices=unit_prices, currency=currencies.pop() if currencies else "ARS",
            )
            await uow.holds.add(hold)  # las líneas de inventario referencian al hold
            for strategy in uow.inventory:
                await strategy.reserve(hold, now)
            if idempotency is not None:  # la respuesta se guarda en la misma transacción del efecto (D6)
                await uow.idempotency.complete(idempotency, 201, hold_view(hold), now)
        return hold

    async def release_hold(
        self,
        identity: Identity,
        hold_id: HoldId,
        expected_version: int,
        idempotency: IdempotencyRequest | None = None,
    ) -> Hold:
        async with self._uow_factory() as uow:
            hold = await uow.holds.get(hold_id)
            if hold is None or str(hold.user_id) != identity.user_id:
                raise HoldNotFound()
            hold.release(expected_version)  # StaleVersion si la versión informada no es la vigente
            await uow.holds.save(hold, expected_version)
            for strategy in uow.inventory:
                await strategy.release(hold, HoldStatus.RELEASED)
            if idempotency is not None:
                await uow.idempotency.complete(idempotency, 200, hold_view(hold), self._clock.now())
        return hold

    async def expire_due(self, limit: int = 100) -> int:
        """Expira los holds vencidos que el job encuentra; devuelve cuántos expiró.

        La corrección no depende de este ciclo (la disponibilidad evalúa held_until). Cada hold va en su
        propia transacción; si otro proceso ya lo resolvió (StaleVersion o transición inválida), se omite.
        """
        now = self._clock.now()
        async with self._uow_factory() as uow:
            due = await uow.holds.list_due(now, limit)
        expired = 0
        for candidate in due:
            try:
                async with self._uow_factory() as uow:
                    hold = await uow.holds.get(candidate.hold_id)
                    if hold is None or hold.status != HoldStatus.HELD or not hold.is_expired(now):
                        continue
                    expected = hold.version
                    hold.expire()
                    await uow.holds.save(hold, expected)
                    for strategy in uow.inventory:
                        await strategy.release(hold, HoldStatus.EXPIRED)
                expired += 1
            except (StaleVersion, InvalidTransition):
                continue
        return expired

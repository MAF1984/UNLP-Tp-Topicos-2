import uuid
from collections.abc import Callable, Sequence

from ticketing_app.application.ports import AdmissionVerifier, Clock, EventSaleStatus, IdempotencyRequest, UnitOfWork
from ticketing_app.application.views import hold_view
from ticketing_app.domain.errors import AdmissionUnavailable, EventNotOnSale, HoldHasOrder, HoldNotFound
from ticketing_app.domain.hold import Hold, HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, SeatId, UserId, ZoneId


class HoldService:
    """Casos de uso de holds: crear, liberar y expirar (D5, D12).

    No distingue asientos de zonas: itera las `InventoryStrategy` del UnitOfWork y cada una atiende su parte.
    """

    def __init__(
        self, uow_factory: Callable[[], UnitOfWork], clock: Clock, admission: AdmissionVerifier | None = None
    ):
        self._uow_factory = uow_factory
        self._clock = clock
        self._admission = admission

    async def create_hold(
        self,
        identity: Identity,
        *,
        event_id: uuid.UUID,
        seat_ids: Sequence[SeatId],
        zones: Sequence[tuple[ZoneId, int]],
        idempotency: IdempotencyRequest | None = None,
        admission_token: str | None = None,
    ) -> Hold:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            # Solo un evento cancelado rechaza ventas; sin event_sale (inventario sin proyección) no cambia nada (D9).
            sale = await uow.catalog.get_event_sale(event_id)
            if sale is not None and sale.status == EventSaleStatus.CANCELLED:
                raise EventNotOnSale()
            # Un evento con sala de espera exige el token de admisión (ADR 003). Sin verificador configurado se falla
            # cerrado: nunca se vende un evento con cola sin poder comprobar la admisión.
            if sale is not None and sale.requires_queue:
                if self._admission is None:
                    raise AdmissionUnavailable()
                await self._admission.verify(admission_token, user_id=identity.user_id, event_id=event_id)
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
            if await uow.orders.get_by_hold(hold_id) is not None:
                # Liberarlo dejaría un pago en curso sin inventario: se cobraría sin entregar (HOLD_HAS_ORDER).
                raise HoldHasOrder()
            hold.release(expected_version)  # StaleVersion si la versión informada no es la vigente
            await uow.holds.save(hold, expected_version)
            for strategy in uow.inventory:
                await strategy.release(hold, HoldStatus.RELEASED)
            if idempotency is not None:
                await uow.idempotency.complete(idempotency, 200, hold_view(hold), self._clock.now())
        return hold

    async def expire_due(self, limit: int = 100) -> int:
        """Expira los holds vencidos del lote (hold, líneas, cupo, orden y su evento: la misma expiración que la reserva
        perezosa de D5). La corrección no depende de este ciclo: la disponibilidad evalúa held_until."""
        async with self._uow_factory() as uow:
            return len(await uow.holds.expire_due(self._clock.now(), limit))

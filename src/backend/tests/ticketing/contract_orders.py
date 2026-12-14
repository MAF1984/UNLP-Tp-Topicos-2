"""Contrato de los repositorios de órdenes, tickets y reembolsos de Ticketing (lo cumplen el fake y PostgreSQL)."""

import uuid
from datetime import timedelta

import pytest

from ticketing_app.domain.errors import StaleVersion
from ticketing_app.domain.hold import Hold
from ticketing_app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from ticketing_app.domain.money import Money
from ticketing_app.domain.order import Order, OrderStatus
from ticketing_app.domain.refund import Refund, RefundStatus
from ticketing_app.domain.ticket import Ticket

LEASE = timedelta(seconds=15)


async def seed_order(uow_factory, clock, *, hold_minutes: float = 10, attempts: int = 1, due: bool = True,
                     payment_id: str | None = None, status: OrderStatus = OrderStatus.PENDING_PAYMENT,
                     user_id: UserId | None = None, event_id: uuid.UUID | None = None) -> Order:
    """Hold + orden con su próximo intento en el pasado (`due`) o a futuro."""
    seat = SeatId.new()
    hold = Hold.create(HoldId.new(), user_id or UserId.new(), event_id or uuid.uuid4(), (seat,), (), now=clock.now(),
                       unit_prices={str(seat): 1500}, currency="ARS", ttl=timedelta(minutes=hold_minutes))
    order = Order.create(OrderId.new(), hold.hold_id, hold.user_id, hold.price())
    order.payment_attempts = attempts
    order.next_payment_attempt_at = clock.now() - timedelta(seconds=1) if due else clock.now() + timedelta(hours=1)
    order.payment_id, order.status = payment_id, status
    async with uow_factory() as uow:
        await uow.holds.add(hold)
        await uow.orders.add(order)
    return order


async def check_order_repository(uow_factory, clock) -> None:
    order = await seed_order(uow_factory, clock)
    async with uow_factory() as uow:
        loaded = await uow.orders.get(order.order_id)
        assert (loaded.order_id, loaded.hold_id, loaded.user_id, loaded.total) == (
            order.order_id, order.hold_id, order.user_id, Money(1500, "ARS"))
        assert (loaded.status, loaded.version, loaded.payment_attempts) == (OrderStatus.PENDING_PAYMENT, 1, 1)
        assert loaded.next_payment_attempt_at == order.next_payment_attempt_at
        assert (await uow.orders.get_by_hold(order.hold_id)).order_id == order.order_id
        assert await uow.orders.get(OrderId.new()) is None and await uow.orders.get_by_hold(HoldId.new()) is None

    # save: lock optimista; los campos de planificación NO se pisan desde una lectura vieja
    async with uow_factory() as uow:
        stale_copy = await uow.orders.get(order.order_id)
        await uow.orders.schedule_payment_retry(order.order_id, clock.now() + timedelta(seconds=99))
        stale_copy.fail("PAYMENTS_REJECTED", "422 X")
        await uow.orders.save(stale_copy, expected_version=1)
    async with uow_factory() as uow:
        saved = await uow.orders.get(order.order_id)
        assert (saved.status, saved.failure_reason, saved.failure_detail, saved.version) == (
            OrderStatus.FAILED, "PAYMENTS_REJECTED", "422 X", 2)
        assert saved.next_payment_attempt_at is None  # una orden que ya no está pendiente no se reintenta
        with pytest.raises(StaleVersion):
            await uow.orders.save(saved, expected_version=1)


async def check_payment_id_clears_the_retry(uow_factory, clock) -> None:
    order = await seed_order(uow_factory, clock)
    async with uow_factory() as uow:
        loaded = await uow.orders.get(order.order_id)
        loaded.register_payment("pay-1")
        await uow.orders.save(loaded, expected_version=1)
        again = await uow.orders.get(order.order_id)
        assert (again.payment_id, again.next_payment_attempt_at) == ("pay-1", None)


async def check_retry_claims(uow_factory, clock) -> None:
    due = await seed_order(uow_factory, clock)
    await seed_order(uow_factory, clock, due=False)  # todavía no vence
    await seed_order(uow_factory, clock, hold_minutes=-1)  # su hold ya venció
    await seed_order(uow_factory, clock, payment_id="pay-x")  # ya tiene pago registrado
    await seed_order(uow_factory, clock, attempts=4)  # agotó los intentos
    await seed_order(uow_factory, clock, status=OrderStatus.FAILED)  # ya no está pendiente

    async with uow_factory() as uow:
        claimed = await uow.orders.claim_payment_retries(clock.now(), LEASE, 10)
    assert [o.order_id for o in claimed] == [due.order_id]
    assert (claimed[0].payment_attempts, claimed[0].next_payment_attempt_at) == (2, clock.now() + LEASE)

    async with uow_factory() as uow:  # con el lease vigente nadie más la reclama
        assert await uow.orders.claim_payment_retries(clock.now(), LEASE, 10) == []
    clock.advance(seconds=16)  # el proceso murió: el lease vence y se puede reclamar de nuevo
    async with uow_factory() as uow:
        again = await uow.orders.claim_payment_retries(clock.now(), LEASE, 10)
    assert [(o.order_id, o.payment_attempts) for o in again] == [(due.order_id, 3)]


async def check_defer_release_and_schedule(uow_factory, clock) -> None:
    order = await seed_order(uow_factory, clock, attempts=2)
    until = clock.now() + timedelta(seconds=30)
    async with uow_factory() as uow:
        assert await uow.orders.defer_payment_retries(clock.now(), until) == 1
        deferred = await uow.orders.get(order.order_id)
        assert (deferred.payment_attempts, deferred.next_payment_attempt_at) == (2, until)  # no consume intento
        assert await uow.orders.defer_payment_retries(clock.now(), until) == 0  # ya no está vencida

        await uow.orders.release_payment_attempt(order.order_id, until + timedelta(seconds=5))
        released = await uow.orders.get(order.order_id)
        assert (released.payment_attempts, released.next_payment_attempt_at) == (1, until + timedelta(seconds=5))


async def check_tickets_and_refunds(uow_factory, clock) -> None:
    order = await seed_order(uow_factory, clock)
    zone = ZoneId.new()
    tickets = [Ticket(order_id=order.order_id, seat_id=SeatId.new())] + [
        Ticket(order_id=order.order_id, zone_id=zone) for _ in range(3)]
    async with uow_factory() as uow:
        await uow.tickets.add_many(tickets)
        assert await uow.tickets.list_by_order(OrderId.new()) == []
    async with uow_factory() as uow:
        listed = await uow.tickets.list_by_order(order.order_id)
        assert {t.ticket_id for t in listed} == {t.ticket_id for t in tickets}
        assert sum(1 for t in listed if t.zone_id) == 3 and sum(1 for t in listed if t.seat_id) == 1

    refund = Refund.request(order.order_id, "pay-1", "FAILED_LATE_PAYMENT", now=clock.now())
    async with uow_factory() as uow:
        assert await uow.refunds.add(refund) is True
        assert await uow.refunds.add(refund) is False  # sin segundo reembolso activo
    async with uow_factory() as uow:
        stored = await uow.refunds.get(refund.refund_id)
        assert (stored.status, stored.payment_id, stored.reason) == (
            RefundStatus.REFUND_IN_PROGRESS, "pay-1", "FAILED_LATE_PAYMENT"
        )
        await uow.refunds.save(stored.complete(), expected_version=stored.version)
    async with uow_factory() as uow:
        assert (await uow.refunds.get(refund.refund_id)).status == RefundStatus.COMPLETED
        assert await uow.refunds.get(uuid.uuid4()) is None


async def check_list_by_user(uow_factory, clock) -> None:
    """Listado de órdenes propias: más recientes primero (desempate por order_id), paginado, filtrable y aislado."""
    from ticketing_app.domain.ids import UserId

    me, other = UserId.new(), UserId.new()
    event = uuid.uuid4()
    mine = []
    for status in (OrderStatus.PAID, OrderStatus.FAILED, OrderStatus.PAID, OrderStatus.PENDING_PAYMENT, OrderStatus.PAID):
        mine.append(await seed_order(uow_factory, clock, user_id=me, status=status, event_id=event))
        clock.advance(seconds=1)
    await seed_order(uow_factory, clock, user_id=other)
    newest_first = [o.order_id for o in reversed(mine)]

    async with uow_factory() as uow:
        items, total = await uow.orders.list_by_user(me, None, page=1, page_size=2)
        assert total == 5 and [i.order_id for i in items] == newest_first[:2]
        first = items[0]
        assert (first.hold_id, first.event_id, first.status, first.total_minor, first.currency, first.version) == (
            mine[-1].hold_id.value, event, OrderStatus.PAID, 1500, "ARS", 1)
        assert first.created_at == clock.now() - timedelta(seconds=1)

        items, total = await uow.orders.list_by_user(me, None, page=3, page_size=2)
        assert total == 5 and [i.order_id for i in items] == newest_first[4:]
        items, total = await uow.orders.list_by_user(me, None, page=4, page_size=2)
        assert total == 5 and items == []

        items, total = await uow.orders.list_by_user(me, OrderStatus.PAID, page=1, page_size=20)
        assert total == 3 and [i.order_id for i in items] == [o.order_id for o in reversed(mine) if o.status == OrderStatus.PAID]
        items, total = await uow.orders.list_by_user(UserId.new(), None, page=1, page_size=20)
        assert (items, total) == ([], 0)

    tied = [await seed_order(uow_factory, clock, user_id=other) for _ in range(3)]  # mismo created_at
    async with uow_factory() as uow:
        items, _ = await uow.orders.list_by_user(other, None, page=1, page_size=20)
    ties = [i.order_id for i in items if i.order_id in {o.order_id for o in tied}]
    assert ties == sorted(ties, key=lambda order_id: str(order_id), reverse=True)

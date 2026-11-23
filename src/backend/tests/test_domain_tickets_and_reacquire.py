"""Tareas 10.5 y 10.7 (dominio): emisión de tickets y readquisición de un hold vencido por pago tardío."""

import uuid
from datetime import timedelta

import pytest

from app.domain.errors import InvalidTransition
from app.domain.hold import Hold, HoldStatus
from app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def hold_of(clock, seats=2, zone_qty=3):
    seat_ids = tuple(SeatId.new() for _ in range(seats))
    zone = ZoneId.new()
    zones = ((zone, zone_qty),) if zone_qty else ()
    prices = {**{str(s): 1500 for s in seat_ids}, **({str(zone): 800} if zone_qty else {})}
    return Hold.create(HoldId.new(), UserId.new(), uuid.uuid4(), seat_ids, zones, now=clock.now(), unit_prices=prices, currency="ARS")


def test_se_emite_un_ticket_por_asiento_y_uno_por_cada_entrada_de_zona(clock):
    """
    GIVEN un hold de 2 asientos y 3 entradas de zona
    WHEN se emiten los tickets de la orden
    THEN son 5: 2 con seat_id y 3 con zone_id (sin seat_id), todos de la orden, con ids distintos
    """
    from app.domain.ticket import issue_tickets

    hold, order_id = hold_of(clock), OrderId.new()
    tickets = issue_tickets(order_id, hold)
    assert len(tickets) == 5 and len({t.ticket_id for t in tickets}) == 5
    assert {t.seat_id for t in tickets if t.seat_id} == set(hold.seat_ids)
    assert [t.zone_id for t in tickets if t.zone_id] == [hold.zones[0][0]] * 3
    assert all(t.order_id == order_id and (t.seat_id is None) != (t.zone_id is None) for t in tickets)


def test_un_hold_vencido_se_puede_readquirir_como_vendido_solo_por_pago_tardio(clock):
    """
    GIVEN un hold EXPIRED
    WHEN llega un pago tardío y se readquiere
    THEN pasa a SOLD (version +1); un hold HELD, RELEASED o ya SOLD no admite readquirir
    """
    hold = hold_of(clock)
    hold.expire()
    hold.reacquire()
    assert (hold.status, hold.version) == (HoldStatus.SOLD, 3)
    for other in (hold_of(clock), hold):
        with pytest.raises(InvalidTransition):
            other.reacquire()
    released = hold_of(clock)
    released.release(expected_version=1)
    with pytest.raises(InvalidTransition):
        released.reacquire()
    assert hold.held_until < clock.now() + timedelta(hours=1)

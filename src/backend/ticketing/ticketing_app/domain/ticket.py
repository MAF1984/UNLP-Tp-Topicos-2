import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from ticketing_app.domain.hold import Hold
from ticketing_app.domain.ids import OrderId, SeatId, ZoneId


class TicketStatus(StrEnum):
    ISSUED = "ISSUED"
    CANCELLED = "CANCELLED"
    REFUND_IN_PROGRESS = "REFUND_IN_PROGRESS"
    REFUNDED = "REFUNDED"


@dataclass(frozen=True)
class Ticket:
    order_id: OrderId
    seat_id: SeatId | None = None
    zone_id: ZoneId | None = None
    ticket_id: uuid.UUID = field(default_factory=uuid.uuid4)
    status: str = TicketStatus.ISSUED


def issue_tickets(order_id: OrderId, hold: Hold) -> list[Ticket]:
    """Un ticket por asiento y uno por cada entrada de zona del hold."""
    tickets = [Ticket(order_id=order_id, seat_id=seat) for seat in hold.seat_ids]
    for zone, quantity in hold.zones:
        tickets.extend(Ticket(order_id=order_id, zone_id=zone) for _ in range(quantity))
    return tickets

from ticketing_app.application.ports import EventAvailability, OrderSummary
from ticketing_app.domain.hold import Hold
from ticketing_app.domain.order import Order
from ticketing_app.domain.ticket import Ticket


def hold_view(hold: Hold) -> dict:
    """Representación JSON del hold que ve la API (y que se guarda como respuesta idempotente)."""
    return {
        "hold_id": str(hold.hold_id),
        "event_id": str(hold.event_id),
        "status": hold.status.value,
        "held_until": hold.held_until.isoformat(),
        "extension_count": hold.extension_count,
        "version": hold.version,
    }


def order_view(order: Order, tickets: list[Ticket]) -> dict:
    """Representación JSON de la orden (GET /orders/{id}): con tickets cuando está PAID y con el motivo si falló."""
    view = {
        "order_id": str(order.order_id),
        "hold_id": str(order.hold_id),
        "status": order.status.value,
        "total_minor": order.total.amount_minor,
        "currency": order.total.currency,
        "version": order.version,
        "tickets": [
            {
                "ticket_id": str(t.ticket_id),
                "seat_id": str(t.seat_id) if t.seat_id else None,
                "zone_id": str(t.zone_id) if t.zone_id else None,
                "status": t.status,
            }
            for t in tickets
        ],
    }
    if order.failure_reason:
        view["failure_reason"], view["failure_detail"] = order.failure_reason, order.failure_detail
    return view


def order_summary_view(summary: OrderSummary) -> dict:
    """Elemento de GET /orders: la orden sin tickets."""
    return {
        "order_id": str(summary.order_id),
        "hold_id": str(summary.hold_id),
        "event_id": str(summary.event_id),
        "status": summary.status.value,
        "total_minor": summary.total_minor,
        "currency": summary.currency,
        "created_at": summary.created_at.isoformat(),
        "version": summary.version,
    }


def availability_view(availability: EventAvailability) -> dict:
    """Cuerpo de GET /events/{id}/availability (y lo que se guarda en la caché)."""
    sections = []
    for s in availability.sections:
        view = {"section_id": str(s.section_id), "type": s.type, "capacity": s.capacity, "available": s.available}
        if s.unavailable_seat_ids is not None:
            view["unavailable_seat_ids"] = [str(i) for i in s.unavailable_seat_ids]
        sections.append(view)
    return {"event_id": str(availability.event_id), "status": availability.status.value, "sections": sections}

import uuid
from typing import Literal

from fastapi import APIRouter, Request

from ticketing_app.application.availability_service import AvailabilityService
from ticketing_app.application.ports import EventAvailability

router = APIRouter(tags=["Availability"])


def availability_view(availability: EventAvailability) -> dict:
    sections = []
    for s in availability.sections:
        view = {"section_id": str(s.section_id), "type": s.type, "capacity": s.capacity, "available": s.available}
        if s.unavailable_seat_ids is not None:
            view["unavailable_seat_ids"] = [str(i) for i in s.unavailable_seat_ids]
        sections.append(view)
    return {"event_id": str(availability.event_id), "status": availability.status.value, "sections": sections}


@router.get("/events/{event_id}/availability", summary="Disponibilidad informativa de un evento (pública)")
async def get_availability(request: Request, event_id: uuid.UUID, include: Literal["seats"] | None = None):
    service: AvailabilityService = request.app.state.availability_service
    return availability_view(await service.get(event_id, include_seats=include == "seats"))

import uuid
from typing import Literal

from fastapi import APIRouter, Request, Response

from ticketing_app.application.availability_service import AvailabilityService
from ticketing_app.infrastructure.api.cache_headers import apply_x_cache

router = APIRouter(tags=["Availability"])


@router.get("/events/{event_id}/availability", summary="Disponibilidad informativa de un evento (pública)")
async def get_availability(request: Request, event_id: uuid.UUID, include: Literal["seats"] | None = None):
    service: AvailabilityService = request.app.state.availability_service
    result = await service.get_cached(event_id, include_seats=include == "seats")
    response = Response(content=result.value, media_type="application/json")
    apply_x_cache(response, result.outcome)
    return response

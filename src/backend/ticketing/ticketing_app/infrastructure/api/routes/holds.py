import uuid

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, Field

from ticketing_app.application.hold_service import HoldService
from ticketing_app.application.views import hold_view
from ticketing_app.domain.errors import Forbidden, IfMatchRequired, InvalidRequest
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, SeatId, ZoneId
from ticketing_app.infrastructure.api.idempotency import run_idempotent

router = APIRouter(tags=["Holds"])


class ZoneItem(BaseModel):
    section_id: uuid.UUID  # = zone_id de zone_inventory (D4)
    quantity: int = Field(ge=1)


class CreateHoldRequest(BaseModel):
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    zones: list[ZoneItem] = Field(default_factory=list, max_length=10)


def _purchaser(request: Request) -> Identity:
    identity = request.app.state.identity.current(request)
    if not identity.can_purchase:
        raise Forbidden()
    return identity


@router.post("/holds", status_code=201, summary="Crear un hold de asientos y/o cupos de zona")
async def create_hold(request: Request, body: CreateHoldRequest):
    identity = _purchaser(request)
    service: HoldService = request.app.state.hold_service

    async def action(idempotency):
        try:
            hold = await service.create_hold(
                identity,
                event_id=body.event_id,
                seat_ids=[SeatId(s) for s in body.seat_ids],
                zones=[(ZoneId(z.section_id), z.quantity) for z in body.zones],
                idempotency=idempotency,
            )
        except ValueError as error:  # p. ej. hold sin asientos ni zonas
            raise InvalidRequest(str(error)) from error
        return 201, hold_view(hold)

    return await run_idempotent(request, identity, action, required=True)


@router.delete("/holds/{hold_id}", summary="Liberar un hold (If-Match con la versión vigente)")
async def release_hold(request: Request, hold_id: uuid.UUID, if_match: str | None = Header(default=None)):
    identity = _purchaser(request)
    try:
        expected_version = int((if_match or "").strip('"'))
    except ValueError as error:
        raise IfMatchRequired() from error
    service: HoldService = request.app.state.hold_service

    async def action(idempotency):
        hold = await service.release_hold(identity, HoldId(hold_id), expected_version, idempotency=idempotency)
        return 200, hold_view(hold)

    # Aquí la clave es opcional: If-Match ya protege la operación (lock optimista por versión).
    return await run_idempotent(request, identity, action, required=False)

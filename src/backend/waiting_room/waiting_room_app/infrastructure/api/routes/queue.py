from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from waiting_room_app.domain.models import PositionView, Principal, QueueStatus
from waiting_room_app.infrastructure.api.auth import client_principal

router = APIRouter(prefix="/waiting-room/events/{event_id}", tags=["Waiting Room"])


class PositionResponse(BaseModel):
    status: QueueStatus
    position: int | None = None
    ahead: int | None = None
    poll_after_ms: int | None = None
    admission_token: str | None = None
    expires_at: str | None = None

    @classmethod
    def from_view(cls, view: PositionView) -> "PositionResponse":
        expires = None
        if view.expires_at_ms is not None:
            expires = datetime.fromtimestamp(view.expires_at_ms / 1000, tz=UTC).isoformat().replace("+00:00", "Z")
        return cls(
            status=view.status, position=view.position, ahead=view.ahead, poll_after_ms=view.poll_after_ms,
            admission_token=view.admission_token, expires_at=expires,
        )


@router.post("/join", response_model=PositionResponse, response_model_exclude_none=True, name="join")
async def join(event_id: UUID, request: Request, principal: Principal = Depends(client_principal)):
    view = await request.app.state.queue_service.join(principal.user_id, str(event_id))
    return PositionResponse.from_view(view)


@router.get("/position", response_model=PositionResponse, response_model_exclude_none=True, name="position")
async def position(event_id: UUID, request: Request, principal: Principal = Depends(client_principal)):
    view = await request.app.state.queue_service.position(principal.user_id, str(event_id))
    return PositionResponse.from_view(view)


@router.delete("/position", status_code=204, name="leave")
async def leave(event_id: UUID, request: Request, principal: Principal = Depends(client_principal)) -> Response:
    await request.app.state.queue_service.leave(principal.user_id, str(event_id))
    return Response(status_code=204)

"""Rutas de privacidad: GET/PATCH /recommendations/preferences y DELETE /recommendations/preferences/history."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from recommendation_app.application.ports import TokenVerifierPort
from recommendation_app.application.preference_service import PreferenceService

router = APIRouter(tags=["Preferences"])


class UserPreferenceUpdateDTO(BaseModel):
    personalization_enabled: bool


class UserPreferenceDTO(BaseModel):
    user_id: str
    personalization_enabled: bool
    updated_at: str


class DeleteHistoryDTO(BaseModel):
    user_id: str
    deleted_purchases: int


async def _require_user_id(request: Request) -> str:
    auth_header = request.headers.get("Authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    token = auth_header[7:].strip()
    verifier: TokenVerifierPort | None = getattr(request.app.state, "token_verifier", None)
    if verifier is None or not token:
        raise HTTPException(status_code=401, detail="Invalid token")
    claims = await verifier.verify_token(token)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return str(claims["sub"])


@router.get("/recommendations/preferences", response_model=UserPreferenceDTO)
async def get_preferences(request: Request) -> UserPreferenceDTO:
    user_id = await _require_user_id(request)
    service: PreferenceService = request.app.state.preference_service
    pref = await service.get_preferences(user_id)
    return UserPreferenceDTO(
        user_id=pref.user_id,
        personalization_enabled=pref.personalization_enabled,
        updated_at=pref.updated_at.isoformat(),
    )


@router.patch("/recommendations/preferences", response_model=UserPreferenceDTO)
async def update_preferences(request: Request, body: UserPreferenceUpdateDTO) -> UserPreferenceDTO:
    user_id = await _require_user_id(request)
    service: PreferenceService = request.app.state.preference_service
    pref = await service.set_personalization(user_id, body.personalization_enabled)
    return UserPreferenceDTO(
        user_id=pref.user_id,
        personalization_enabled=pref.personalization_enabled,
        updated_at=pref.updated_at.isoformat(),
    )


@router.delete("/recommendations/preferences/history", response_model=DeleteHistoryDTO)
async def delete_history(request: Request) -> DeleteHistoryDTO:
    user_id = await _require_user_id(request)
    service: PreferenceService = request.app.state.preference_service
    deleted = await service.delete_history(user_id)
    return DeleteHistoryDTO(user_id=user_id, deleted_purchases=deleted)

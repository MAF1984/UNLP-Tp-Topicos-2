"""Ruta GET /recommendations (pública con autenticación JWT opcional)."""

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from recommendation_app.application.ports import TokenVerifierPort
from recommendation_app.application.recommendation_service import RecommendationService
from recommendation_app.infrastructure.tracing import llm_ms_var, llm_tokens_var

router = APIRouter(tags=["Recommendations"])


class RecommendationItemDTO(BaseModel):
    event_id: str
    title: str
    description: str = ""
    category: str
    venue_city: str = ""
    starts_at: str
    motivo: str | None = None
    afinidad: float


class RecommendationListDTO(BaseModel):
    items: list[RecommendationItemDTO]
    personalized: bool
    degraded: bool
    strategy: str


async def _extract_optional_user_id(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    verifier: TokenVerifierPort | None = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        return None
    claims = await verifier.verify_token(token)
    if not claims:
        return None
    sub = claims.get("sub")
    return str(sub) if sub else None


@router.get("/recommendations", response_model=RecommendationListDTO)
async def get_recommendations(
    request: Request,
    q: str | None = Query(default=None, max_length=300),
    limit: int = Query(default=5, ge=1, le=50),
) -> RecommendationListDTO:
    service: RecommendationService = request.app.state.recommendation_service
    user_id = await _extract_optional_user_id(request)
    result = await service.get_recommendations(user_id=user_id, query=q, limit=limit)

    llm_ms_var.set(result.llm_ms)
    llm_tokens_var.set(result.llm_tokens)
    request.state.llm_ms = result.llm_ms
    request.state.llm_tokens = result.llm_tokens

    return RecommendationListDTO(
        items=[
            RecommendationItemDTO(
                event_id=it.event_id,
                title=it.title,
                description=it.description,
                category=it.category,
                venue_city=it.venue_city,
                starts_at=it.starts_at.isoformat(),
                motivo=it.motivo,
                afinidad=it.afinidad,
            )
            for it in result.items
        ],
        personalized=result.personalized,
        degraded=result.degraded,
        strategy=result.strategy,
    )

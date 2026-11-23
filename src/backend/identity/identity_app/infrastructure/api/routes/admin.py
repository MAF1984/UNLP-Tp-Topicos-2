from uuid import UUID

from fastapi import APIRouter, Depends, Request

from identity_app.application.admin_service import AdminService
from identity_app.domain.entities import Role
from identity_app.infrastructure.api.dependencies import (
    AuthenticatedClaims,
    get_admin_service,
    require_role,
)
from identity_app.infrastructure.api.schemas import (
    UpdateRoleRequest,
    UpdateStatusRequest,
    UserResponse,
)

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.patch(
    "/users/{user_id}/role",
    response_model=UserResponse,
    summary="Cambiar rol de usuario",
)
async def update_user_role(
    user_id: UUID,
    payload: UpdateRoleRequest,
    request: Request,
    claims: AuthenticatedClaims = Depends(require_role(Role.ADMIN)),
    service: AdminService = Depends(get_admin_service),
):
    trace_id = request.headers.get("traceparent") or request.headers.get("X-Request-ID")
    updated = await service.update_role(
        actor_id=str(claims.user_id),
        actor_role=claims.role,
        target_user_id=user_id,
        new_role=payload.role,
        trace_id=trace_id,
    )
    return UserResponse.from_entity(updated)


@router.patch(
    "/users/{user_id}/status",
    response_model=UserResponse,
    summary="Habilitar o deshabilitar usuario",
)
async def update_user_status(
    user_id: UUID,
    payload: UpdateStatusRequest,
    request: Request,
    claims: AuthenticatedClaims = Depends(require_role(Role.ADMIN)),
    service: AdminService = Depends(get_admin_service),
):
    trace_id = request.headers.get("traceparent") or request.headers.get("X-Request-ID")
    updated = await service.update_status(
        actor_id=str(claims.user_id),
        actor_role=claims.role,
        target_user_id=user_id,
        is_active=payload.is_active,
        trace_id=trace_id,
    )
    return UserResponse.from_entity(updated)

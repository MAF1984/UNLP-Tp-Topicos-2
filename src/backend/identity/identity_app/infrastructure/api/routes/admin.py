from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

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
    UserPageResponse,
    UserResponse,
)

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.get(
    "/users",
    response_model=UserPageResponse,
    summary="Listar y buscar usuarios paginados",
)
async def list_users(
    q: str | None = Query(default=None, max_length=100),
    role: str | None = Query(default=None),
    ids: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    _claims: AuthenticatedClaims = Depends(require_role(Role.ADMIN)),
    service: AdminService = Depends(get_admin_service),
):
    items, total = await service.list_users(q=q, role=role, ids=ids, page=page, page_size=page_size)
    return UserPageResponse(
        items=[UserResponse.from_entity(u) for u in items],
        total=total,
        page=page,
        page_size=page_size,
    )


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

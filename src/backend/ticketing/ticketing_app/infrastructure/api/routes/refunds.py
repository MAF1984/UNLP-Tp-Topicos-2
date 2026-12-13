import uuid

from fastapi import APIRouter, Body, Query, Request, Response
from pydantic import BaseModel, Field

from ticketing_app.application.refund_service import RefundService
from ticketing_app.domain.identity import Role
from ticketing_app.domain.ids import OrderId
from ticketing_app.domain.refund import RefundStatus
from ticketing_app.infrastructure.api.auth import purchaser, require_roles
from ticketing_app.infrastructure.api.idempotency import run_idempotent

router = APIRouter(tags=["Refunds"])


class CreateRefundRequest(BaseModel):
    order_id: uuid.UUID
    reason: str = Field(default="", max_length=500)


class ApproveRefundRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class RejectRefundRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/refunds", status_code=201, summary="Solicita la devolución de una orden PAID (solo client)")
async def create_refund(request: Request, body: CreateRefundRequest):
    identity = await purchaser(request)
    service: RefundService = request.app.state.refund_service

    async def action(idempotency):
        created = await service.request_refund(
            identity,
            order_id=OrderId(body.order_id),
            reason=body.reason,
            idempotency=idempotency,
        )
        return created.status_code, created.body

    response = await run_idempotent(request, identity, action, required=True)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/refunds", summary="Lista devoluciones paginadas (client ve propias; admin ve todas)")
async def list_refunds(
    request: Request,
    response: Response,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    status: RefundStatus | None = None,
):
    identity = await require_roles(request, Role.CLIENT, Role.ADMIN)
    service: RefundService = request.app.state.refund_service
    payload = await service.list_refunds(identity, status=status, page=page, page_size=page_size)
    response.headers["Cache-Control"] = "private, no-store"
    return payload


@router.get("/refunds/{refund_id}", summary="Consulta el estado de una devolución (dueño o admin)")
async def get_refund(request: Request, response: Response, refund_id: uuid.UUID):
    identity = await require_roles(request, Role.CLIENT, Role.ADMIN)
    service: RefundService = request.app.state.refund_service
    payload = await service.get_refund(identity, refund_id)
    response.headers["Cache-Control"] = "private, no-store"
    return payload


@router.post(
    "/refunds/{refund_id}/approve",
    summary="Aprueba una devolución e inicia la Saga hacia Payments (solo admin)",
)
async def approve_refund(
    request: Request,
    refund_id: uuid.UUID,
    body: ApproveRefundRequest | None = Body(default=None),
):
    identity = await require_roles(request, Role.ADMIN)
    service: RefundService = request.app.state.refund_service
    return await service.approve_refund(identity, refund_id, note=body.note if body is not None else None)


@router.post("/refunds/{refund_id}/reject", summary="Rechaza una devolución manteniendo tickets válidos (solo admin)")
async def reject_refund(request: Request, refund_id: uuid.UUID, body: RejectRefundRequest):
    identity = await require_roles(request, Role.ADMIN)
    service: RefundService = request.app.state.refund_service
    return await service.reject_refund(identity, refund_id, reason=body.reason)

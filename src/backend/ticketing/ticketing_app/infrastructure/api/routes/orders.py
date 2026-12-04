import uuid

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ticketing_app.application.order_service import OrderService
from ticketing_app.application.views import order_view
from ticketing_app.domain.ids import HoldId, OrderId
from ticketing_app.infrastructure.api.auth import purchaser
from ticketing_app.infrastructure.api.idempotency import run_idempotent

router = APIRouter(tags=["Orders"])


class CreateOrderRequest(BaseModel):
    hold_id: uuid.UUID


@router.post("/orders", status_code=202, summary="Confirmar la compra de un hold (crea la orden e inicia el pago)")
async def create_order(request: Request, body: CreateOrderRequest):
    identity = await purchaser(request)
    service: OrderService = request.app.state.order_service

    async def action(idempotency):
        created = await service.create_order(identity, HoldId(body.hold_id), idempotency=idempotency)
        return created.status_code, created.body

    return await run_idempotent(request, identity, action, required=True)


@router.get("/orders/{order_id}", summary="Consultar el estado de una orden propia")
async def get_order(request: Request, order_id: uuid.UUID):
    identity = await purchaser(request)
    service: OrderService = request.app.state.order_service
    order, tickets = await service.get_order(identity, OrderId(order_id))
    return order_view(order, tickets)

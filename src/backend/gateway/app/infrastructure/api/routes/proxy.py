import uuid

from app.application.proxy_service import ProxyService
from fastapi import APIRouter, Request, Response

router = APIRouter(tags=["Compra"])


async def _forward(request: Request) -> Response:
    service: ProxyService = request.app.state.proxy_service
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    result = await service.handle(
        request.method, target, list(request.headers.items()), await request.body(), request.state.request_id
    )
    return Response(content=result.body, status_code=result.status, headers=result.headers)


# Solo las rutas de compra de D13: /payments y /webhooks/gateway son internos y NO se exponen.
@router.post("/holds", summary="Crear un hold")
async def create_hold(request: Request) -> Response:
    return await _forward(request)


@router.delete("/holds/{hold_id:uuid}", summary="Liberar un hold")
async def release_hold(request: Request, hold_id: uuid.UUID) -> Response:
    return await _forward(request)


@router.post("/orders", summary="Confirmar la compra de un hold")
async def create_order(request: Request) -> Response:
    return await _forward(request)


@router.get("/orders/{order_id:uuid}", summary="Consultar una orden")
async def get_order(request: Request, order_id: uuid.UUID) -> Response:
    return await _forward(request)

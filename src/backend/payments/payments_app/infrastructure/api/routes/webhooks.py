from fastapi import APIRouter, Request

from payments_app.application.webhook_service import WebhookService

router = APIRouter(tags=["Webhooks"])


@router.post("/webhooks/gateway", summary="Confirmación asíncrona de la pasarela (firmada con HMAC-SHA256)")
async def gateway_webhook(request: Request):
    service: WebhookService = request.app.state.webhook_service
    raw = await request.body()  # se firma el cuerpo EXACTO: no se reserializa ni se loguea
    result = await service.handle(raw, request.headers.get("X-Signature", ""), request.headers.get("X-Timestamp", ""))
    return {"status": result.value}

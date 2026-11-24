import uuid

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from payments_app.application.payment_service import PaymentService
from payments_app.domain.errors import IdempotencyKeyRequired
from payments_app.domain.payment import Payment

router = APIRouter(tags=["Payments"])


class CreatePaymentRequest(BaseModel):
    # extra="forbid": todo campo no previsto (p. ej. número de tarjeta o CVV) se rechaza y no se persiste ni se loguea.
    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID
    amount_minor: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


def payment_view(payment: Payment) -> dict:
    return {
        "payment_id": str(payment.payment_id),
        "order_id": str(payment.order_id),
        "amount_minor": payment.amount.amount_minor,
        "currency": payment.amount.currency,
        "status": payment.status.value,
        "gateway_ref": payment.gateway_ref,
        "version": payment.version,
    }


@router.post("/payments", summary="Crear (o repetir) un pago")
async def create_payment(
    request: Request, body: CreatePaymentRequest, idempotency_key: str | None = Header(default=None)
):
    try:
        key = str(uuid.UUID(idempotency_key or ""))
    except ValueError as error:
        raise IdempotencyKeyRequired() from error
    service: PaymentService = request.app.state.payment_service
    outcome = await service.create_payment(
        order_id=body.order_id, amount_minor=body.amount_minor, currency=body.currency, idempotency_key=key
    )
    return JSONResponse(status_code=outcome.status_code, content=payment_view(outcome.payment))


@router.get("/payments/{payment_id}", summary="Consultar un pago")
async def get_payment(request: Request, payment_id: uuid.UUID):
    service: PaymentService = request.app.state.payment_service
    return payment_view(await service.get_payment(payment_id))

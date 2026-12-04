import json
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum

from payments_app.application.payment_resolution import apply_gateway_result
from payments_app.application.ports import ChargeResult, Clock, GatewayStatus, UnitOfWork
from payments_app.application.webhook_signature import verify
from payments_app.domain.errors import InvalidSignature
from payments_app.domain.payment import PaymentStatus

TOLERANCE = timedelta(minutes=5)


class WebhookResult(StrEnum):
    PROCESSED = "processed"  # cambió el estado de un pago
    DUPLICATE = "duplicate"  # event_id ya recibido
    IGNORED = "ignored"  # referencia desconocida o pago que ya no admite cambios


class WebhookService:
    """Confirmaciones de la pasarela (D11): firma HMAC-SHA256, ventana de ±5 min y deduplicación por event_id.

    Es el único camino de las confirmaciones asíncronas: el webhook HTTP y la `late_confirmation` del mock lo comparten.
    """

    def __init__(
        self, uow_factory: Callable[[], UnitOfWork], clock: Clock, secret: str, tolerance: timedelta = TOLERANCE
    ):
        self._uow_factory = uow_factory
        self._clock = clock
        self._secret = secret
        self._tolerance = tolerance

    def _authenticate(self, raw: bytes, signature: str, timestamp: str) -> None:
        try:
            sent_at = datetime.fromisoformat(timestamp)
        except (TypeError, ValueError) as error:
            raise InvalidSignature() from error
        if sent_at.tzinfo is None or abs(self._clock.now() - sent_at) > self._tolerance:
            raise InvalidSignature("La marca de tiempo está fuera de la ventana permitida")
        if not verify(self._secret, timestamp, raw, signature):
            raise InvalidSignature()

    async def handle(self, raw: bytes, signature: str, timestamp: str) -> WebhookResult:
        self._authenticate(raw, signature, timestamp)  # una firma inválida no consume el event_id ni cambia nada
        try:
            event = json.loads(raw)
            event_id, kind, reference = event["event_id"], event["type"], event["payment_ref"]
            status = {"payment.succeeded": GatewayStatus.SUCCEEDED, "payment.failed": GatewayStatus.FAILED}[kind]
        except (ValueError, KeyError, TypeError) as error:
            raise InvalidSignature("Evento de la pasarela inválido") from error

        async with self._uow_factory() as uow:
            if not await uow.webhooks.register(event_id, self._clock.now()):
                return WebhookResult.DUPLICATE
            payment = await uow.payments.get_by_key(reference)
            if payment is None or payment.status not in (PaymentStatus.PENDING, PaymentStatus.UNKNOWN):
                return WebhookResult.IGNORED
            gateway_ref = event.get("gateway_ref")
            await apply_gateway_result(uow, payment, ChargeResult(status, gateway_ref or f"gw-{event_id}"))
        return WebhookResult.PROCESSED

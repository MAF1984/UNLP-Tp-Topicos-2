import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable

from payments_app.application.ports import ChargeResult, Clock, GatewayStatus, PaymentGatewayPort, RefundResult
from payments_app.application.webhook_signature import sign
from payments_app.infrastructure.adapters.system_clock import SystemClock
from payments_app.infrastructure.settings import BEHAVIORS, RESOLUTIONS

WebhookSink = Callable[[bytes, str, str], Awaitable[object]]


class MockPaymentGateway(PaymentGatewayPort):
    """Pasarela simulada y configurable (D11) con un libro de cobros por clave de idempotencia.

    - `success` / `reject`: responden SUCCEEDED / FAILED.
    - `timeout`: registra el cobro (con el resultado de `timeout_resolves_to`) pero no responde; el llamador agota su
      plazo y luego consulta con `lookup`.
    - `late_confirmation`: responde PENDING y, tras `late_delay_s`, entrega la confirmación como un webhook FIRMADO
      con el secreto compartido a `webhook_sink` (el mismo caso de uso que el endpoint HTTP).
    """

    def __init__(
        self,
        behavior: str = "success",
        timeout_resolves_to: str = "succeeded",
        late_delay_s: float = 2.0,
        secret: str = "dev-webhook-secret",
        clock: Clock | None = None,
    ):
        if behavior not in BEHAVIORS or timeout_resolves_to not in RESOLUTIONS:
            raise ValueError("Configuración inválida del mock de la pasarela")
        self.behavior = behavior
        self.timeout_resolves_to = timeout_resolves_to
        self.late_delay_s = late_delay_s
        self._secret = secret
        self._clock = clock or SystemClock()
        self.webhook_sink: WebhookSink | None = None
        self.charges: dict[str, dict] = {}
        self.refunds: dict[str, int] = {}
        self._tasks: set[asyncio.Task] = set()

    # ---- libro (para verificar "un solo cobro" en los tests)
    def charge_count(self, idempotency_key: str) -> int:
        return 1 if idempotency_key in self.charges else 0

    def refund_count(self, refund_id: str) -> int:
        return self.refunds.get(refund_id, 0)

    # ---- puerto
    async def charge(self, *, idempotency_key: str, amount_minor: int, currency: str) -> ChargeResult:
        if idempotency_key not in self.charges:
            status = {
                "success": GatewayStatus.SUCCEEDED,
                "reject": GatewayStatus.FAILED,
                "timeout": GatewayStatus.SUCCEEDED if self.timeout_resolves_to == "succeeded" else GatewayStatus.FAILED,
                "late_confirmation": GatewayStatus.PENDING,
            }[self.behavior]
            self.charges[idempotency_key] = {
                "status": status,
                "gateway_ref": f"gw-{uuid.uuid4().hex[:12]}" if status == GatewayStatus.SUCCEEDED else None,
                "amount_minor": amount_minor,
                "currency": currency,
            }
            if self.behavior == "late_confirmation":
                task = asyncio.create_task(self._confirm_later(idempotency_key))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        if self.behavior == "timeout":
            await asyncio.sleep(3600)  # la pasarela no responde: el llamador agota su plazo
        entry = self.charges[idempotency_key]
        return ChargeResult(entry["status"], entry["gateway_ref"])

    async def lookup(self, idempotency_key: str) -> ChargeResult | None:
        entry = self.charges.get(idempotency_key)
        return ChargeResult(entry["status"], entry["gateway_ref"]) if entry else None

    async def refund(self, *, refund_id: str, idempotency_key: str, amount_minor: int) -> RefundResult:
        self.refunds.setdefault(refund_id, 1)  # el libro registra un único reembolso por refund_id
        return RefundResult(success=True)

    # ---- confirmación tardía
    async def _confirm_later(self, idempotency_key: str) -> None:
        await asyncio.sleep(self.late_delay_s)
        entry = self.charges[idempotency_key]
        entry["status"], entry["gateway_ref"] = GatewayStatus.SUCCEEDED, f"gw-{uuid.uuid4().hex[:12]}"
        if self.webhook_sink is None:
            return
        raw = json.dumps(
            {
                "event_id": str(uuid.uuid4()),
                "type": "payment.succeeded",
                "payment_ref": idempotency_key,
                "gateway_ref": entry["gateway_ref"],
            }
        ).encode()
        timestamp = self._clock.now().isoformat()
        await self.webhook_sink(raw, sign(self._secret, timestamp, raw), timestamp)

import asyncio
import uuid

import httpx

from ticketing_app.application.ports import PaymentsClient
from ticketing_app.domain.errors import PaymentsCallFailed, PaymentsRejected
from ticketing_app.infrastructure.tracing import request_id_var, trace_id_var, traceparent_var

# 408 y 429 son transitorios (Payments pidió esperar): se tratan como un fallo reintentable, no como un rechazo.
TRANSIENT_4XX = {408, 429}


class PaymentsHttpClient(PaymentsClient):
    """Cliente HTTP de Payments (D7, D8): `POST /payments` con `Idempotency-Key = order_id` y `X-Request-ID`.

    - `httpx.AsyncClient` dedicado con límite de conexiones y timeout propios, más un semáforo equivalente (bulkhead).
    - Clasificación: 2xx (incluido 202 UNKNOWN) es éxito; un 4xx es `PaymentsRejected` (Payments respondió y el rechazo
      es definitivo), salvo 408 y 429, que son transitorios; timeout, error de conexión, 5xx, 408, 429 o una respuesta
      ilegible son `PaymentsCallFailed`.
    - Sin reintentos en el camino síncrono: el reintento lo hace el cliente con la misma clave.
    - La consulta previa del estado del circuito (`ensure_available`) la resuelve el decorador del breaker.
    """

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 6.0,
        max_connections: int = 50,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_connections = max_connections
        self._semaphore = asyncio.Semaphore(max_connections)
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_s),
            limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections),
            transport=transport,
        )

    async def ensure_available(self) -> None:
        return None

    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        headers = {
            "Idempotency-Key": order_id,
            "X-Request-ID": request_id_var.get() or trace_id_var.get() or str(uuid.uuid4()),
        }
        traceparent = traceparent_var.get()
        if traceparent:
            headers["traceparent"] = traceparent
        body = {"order_id": order_id, "amount_minor": amount_minor, "currency": currency}
        try:
            async with self._semaphore:
                response = await self._client.post("/payments", json=body, headers=headers)
        except httpx.HTTPError as error:  # timeout, conexión, protocolo o pool agotado
            raise PaymentsCallFailed(f"Payments no respondió: {error!r}") from error

        if response.status_code >= 500 or response.status_code in TRANSIENT_4XX:
            raise PaymentsCallFailed(f"Payments respondió {response.status_code}")
        if 400 <= response.status_code < 500:
            code = None
            try:
                code = response.json().get("code")
            except (ValueError, AttributeError):
                pass
            raise PaymentsRejected(status=response.status_code, upstream_code=code)
        try:
            data = response.json()
            return {"payment_id": data["payment_id"], "status": data["status"]}
        except (ValueError, KeyError, TypeError) as error:
            raise PaymentsCallFailed("Respuesta ilegible de Payments") from error

    async def aclose(self) -> None:
        await self._client.aclose()

import os

import httpx

from gateway_app.application.ports import ProxyResponse, UpstreamProxyPort

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)


def sanitize_outbound_headers(
    incoming: dict[str, str],
    request_id: str,
    traceparent: str,
) -> dict[str, str]:
    """Elimina headers hop-by-hop y cualquier X-User-* enviado por el cliente."""
    cleaned: dict[str, str] = {}
    for k, v in incoming.items():
        low = k.lower()
        if low in HOP_BY_HOP_HEADERS or low.startswith("x-user-"):
            continue
        cleaned[k] = v
    cleaned["X-Request-ID"] = request_id
    cleaned["traceparent"] = traceparent
    return cleaned


class HttpxUpstreamProxy(UpstreamProxyPort):
    """Proxy HTTP genérico por upstream con timeout de 5 s y soporte de transport inyectable.

    Mantiene un `httpx.AsyncClient` persistente por upstream (pool de conexiones con keep-alive), creado en la primera
    solicitud a ese upstream y cerrado con `aclose()` al apagar el Gateway (change 15-gateway-connection-pool).
    """

    def __init__(
        self,
        upstreams: dict[str, str] | None = None,
        *,
        timeout_seconds: float = 5.0,
        timeouts: dict[str, float] | None = None,
        transports: dict[str, httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        self._upstreams = upstreams or {
            "identity": os.getenv("IDENTITY_SERVICE_URL", "http://identity:8001").rstrip("/"),
            "ticketing": os.getenv("TICKETING_SERVICE_URL", "http://ticketing:8000").rstrip("/"),
            "catalog": os.getenv("CATALOG_SERVICE_URL", "http://catalog:8002").rstrip("/"),
            "recommendation": os.getenv("RECOMMENDATION_SERVICE_URL", "http://recommendation:8003").rstrip("/"),
            "waiting-room": os.getenv("WAITING_ROOM_SERVICE_URL", "http://waiting-room:8004").rstrip("/"),
        }
        self._timeout = timeout_seconds
        # POST /orders espera la llamada de Ticketing a Payments (hasta 6 s): con 5 s el Gateway devolvería 504
        # con la orden ya creada. Cada upstream puede tener su propio plazo.
        reco_timeout = float(os.getenv("RECOMMENDATION_TIMEOUT_S", "3.5"))
        self._timeouts = {"ticketing": 10.0, "recommendation": reco_timeout, **(timeouts or {})}
        self._transports = transports or {}
        # `keepalive_expiry` queda por debajo del `timeout_keep_alive` de uvicorn en los upstreams (5 s): el Gateway
        # descarta la conexión antes de que el upstream la cierre y nunca envía por una conexión ya muerta.
        self._limits = httpx.Limits(
            max_connections=int(os.getenv("GATEWAY_POOL_MAX_CONNECTIONS", "200")),
            max_keepalive_connections=int(os.getenv("GATEWAY_POOL_MAX_KEEPALIVE", "100")),
            keepalive_expiry=float(os.getenv("GATEWAY_POOL_KEEPALIVE_EXPIRY_S", "4.0")),
        )
        self._clients: dict[str, httpx.AsyncClient] = {}

    def timeout_for(self, upstream: str) -> float:
        return self._timeouts.get(upstream, self._timeout)

    def _client_for(self, upstream: str) -> httpx.AsyncClient:
        """Cliente persistente del upstream; se crea al primer uso (sin `await`, así que no hay carrera en el loop)."""
        client = self._clients.get(upstream)
        if client is None:
            client_kwargs: dict = {"timeout": self.timeout_for(upstream), "limits": self._limits}
            transport = self._transports.get(upstream)
            if transport is not None:
                client_kwargs["transport"] = transport
            client = self._clients[upstream] = httpx.AsyncClient(**client_kwargs)
        return client

    async def aclose(self) -> None:
        """Cierra todos los clientes creados y libera sus conexiones; es idempotente."""
        clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            await client.aclose()

    async def forward(
        self,
        upstream: str,
        method: str,
        path: str,
        query: str,
        headers: dict[str, str],
        body: bytes,
    ) -> ProxyResponse:
        base_url = self._upstreams[upstream].rstrip("/")
        url = f"{base_url}{path}"
        if query:
            url = f"{url}?{query}"

        resp = await self._client_for(upstream).request(
            method=method,
            url=url,
            headers=headers,
            content=body,
        )

        out_headers = {
            k: v for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP_HEADERS
        }
        return ProxyResponse(
            status_code=resp.status_code,
            content=resp.content,
            headers=out_headers,
        )

import httpx
from app.application.ports import UpstreamPort, UpstreamRequest, UpstreamResponse
from app.domain.errors import UpstreamTimeout, UpstreamUnavailable


class HttpUpstream(UpstreamPort):
    """Cliente HTTP hacia Ticketing. Sin reintentos: reintenta el cliente con la misma Idempotency-Key."""

    def __init__(self, base_url: str, timeout_s: float = 10.0, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport)

    async def forward(self, request: UpstreamRequest) -> UpstreamResponse:
        try:
            response = await self._client.request(
                request.method, request.path, headers=request.headers, content=request.body
            )
        except httpx.TimeoutException as error:
            raise UpstreamTimeout() from error
        except httpx.HTTPError as error:
            raise UpstreamUnavailable() from error
        return UpstreamResponse(response.status_code, dict(response.headers), response.content)

    async def aclose(self) -> None:
        await self._client.aclose()

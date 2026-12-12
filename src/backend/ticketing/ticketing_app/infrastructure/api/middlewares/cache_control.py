from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class PurchaseCacheControlMiddleware(BaseHTTPMiddleware):
    """Las respuestas del camino de compra no se almacenan (ADR 004, regla 1): holds `no-store` y órdenes
    `private, no-store`, también en los errores. No pisa un `Cache-Control` que la ruta ya haya fijado."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        path = request.url.path
        if "cache-control" not in response.headers:
            if path == "/holds" or path.startswith("/holds/"):
                response.headers["Cache-Control"] = "no-store"
            elif path == "/orders" or path.startswith("/orders/"):
                response.headers["Cache-Control"] = "private, no-store"
        return response

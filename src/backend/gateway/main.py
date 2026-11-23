import os
from contextlib import asynccontextmanager

from app.application.ports import AuthenticatorPort, UpstreamPort
from app.application.proxy_service import ProxyService
from app.infrastructure.adapters.authenticators import build_authenticator
from app.infrastructure.adapters.http_upstream import HttpUpstream
from app.infrastructure.api.errors import register_error_handlers
from app.infrastructure.api.middlewares.request_logging import RequestLoggingMiddleware
from app.infrastructure.api.routes import health, proxy
from fastapi import FastAPI


def create_app(authenticator: AuthenticatorPort | None = None, upstream: UpstreamPort | None = None) -> FastAPI:
    """Fábrica del Gateway: la autenticación y el servicio de destino se inyectan (fakes en tests)."""
    owned = None
    if upstream is None:
        owned = upstream = HttpUpstream(os.getenv("TICKETING_URL", "http://ticketing:8000"))
    authenticator = authenticator or build_authenticator(os.getenv("GATEWAY_AUTH_MODE"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if owned is not None:
            await owned.aclose()

    app = FastAPI(
        title="Ticketera Virtual - API Gateway",
        version="1.0.0",
        description="Punto único de entrada y orquestador BFF de la plataforma de venta de tickets.",
        lifespan=lifespan,
    )
    app.state.proxy_service = ProxyService(authenticator, upstream)

    # Registro de middlewares y manejo de errores
    app.add_middleware(RequestLoggingMiddleware)
    register_error_handlers(app)

    # Registro de routers
    app.include_router(health.router)
    app.include_router(proxy.router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)

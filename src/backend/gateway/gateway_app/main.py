import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from gateway_app.application.ports import TokenVerifierPort, UpstreamProxyPort
from gateway_app.application.rbac_service import RBACService
from gateway_app.domain.route_policy import RoutePolicy
from gateway_app.infrastructure.adapters.identity_proxy import HttpxUpstreamProxy
from gateway_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from gateway_app.infrastructure.api.metrics import start_internal_metrics_server
from gateway_app.infrastructure.api.middleware import GatewayMiddleware
from gateway_app.infrastructure.api.routes import admin_ping, health
from gateway_app.infrastructure.api.routes.proxy import build_proxy_router
from gateway_app.infrastructure.route_table import ROUTE_TABLE


def create_gateway_app(
    *,
    token_verifier: TokenVerifierPort | None = None,
    proxy: UpstreamProxyPort | None = None,
    route_table: tuple[RoutePolicy, ...] = ROUTE_TABLE,
) -> FastAPI:
    verifier = token_verifier or JWKSVerifier(
        issuer=os.getenv("JWT_ISSUER", "ticketera-identity"),
        audience=os.getenv("JWT_AUDIENCE", "ticketera-api"),
    )
    upstream_proxy = proxy or HttpxUpstreamProxy()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        start_internal_metrics_server()
        try:
            yield
        finally:
            await upstream_proxy.aclose()

    application = FastAPI(
        title="Ticketera Virtual - API Gateway",
        version="1.0.0",
        description="Punto único de entrada, RBAC stateless y observabilidad de la plataforma.",
        lifespan=lifespan,
    )
    application.add_middleware(
        GatewayMiddleware,
        route_table=route_table,
        token_verifier=verifier,
        rbac_service=RBACService(),
    )
    application.include_router(health.router)
    application.include_router(admin_ping.router)
    application.include_router(build_proxy_router(upstream_proxy))
    return application


app = create_gateway_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("gateway_app.main:app", host="0.0.0.0", port=8000, reload=True)

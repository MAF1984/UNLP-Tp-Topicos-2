import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from payments_app.application.payment_service import PaymentService
from payments_app.application.ports import Clock, PaymentGatewayPort
from payments_app.application.refund_service import RefundService
from payments_app.application.unknown_resolver import UnknownPaymentResolver
from payments_app.application.webhook_service import WebhookService
from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway
from payments_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork
from payments_app.infrastructure.adapters.system_clock import SystemClock
from payments_app.infrastructure.api.errors import register_error_handlers
from payments_app.infrastructure.api.middlewares.request_logging import (
    RequestLoggingMiddleware,
    metrics_response,
)
from payments_app.infrastructure.api.routes import health, payments, webhooks
from payments_app.infrastructure.background import BackgroundTasks, background_enabled
from payments_app.infrastructure.settings import GatewaySettings

SERVICE_SCHEMA = "payments"


def _default_engine() -> AsyncEngine:
    """Motor del runtime: rol limitado al esquema payments (DATABASE_URL, ADR 001). No se conecta hasta usarse."""
    return create_async_engine(
        os.environ["DATABASE_URL"],
        pool_size=int(os.getenv("DB_POOL_SIZE", "20")),
        max_overflow=0,
        connect_args={"server_settings": {"search_path": SERVICE_SCHEMA}},
    )


def create_app(
    clock: Clock | None = None,
    engine: AsyncEngine | None = None,
    gateway: PaymentGatewayPort | None = None,
    webhook_secret: str | None = None,
    gateway_timeout_s: float | None = None,
) -> FastAPI:
    """Fábrica de la app: los puertos se inyectan (adaptadores reales en runtime, fakes en tests)."""
    clock = clock or SystemClock()
    settings = GatewaySettings.from_env()
    if engine is None and os.getenv("DATABASE_URL"):
        engine = _default_engine()
    gateway = gateway or MockPaymentGateway(
        behavior=settings.behavior,
        timeout_resolves_to=settings.timeout_resolves_to,
        late_delay_s=settings.late_delay_s,
        secret=settings.webhook_secret,
        clock=clock,
    )
    secret = webhook_secret or settings.webhook_secret
    timeout_s = gateway_timeout_s if gateway_timeout_s is not None else settings.timeout_s

    state: dict = {}
    if engine is not None:
        uow_factory = lambda: PostgresUnitOfWork(engine, clock)  # noqa: E731
        state["payment_service"] = PaymentService(uow_factory, gateway, clock, timeout_s=timeout_s)
        state["webhook_service"] = WebhookService(uow_factory, clock, secret=secret)
        state["resolver"] = UnknownPaymentResolver(uow_factory, gateway, clock)
        state["refund_service"] = RefundService(
            uow_factory, gateway, clock, timeout_s=timeout_s,
            resume_after_s=settings.refund_resume_after_s, retry_cap_s=settings.refund_retry_cap_s,
        )
        if hasattr(gateway, "webhook_sink") and gateway.webhook_sink is None:
            gateway.webhook_sink = state[
                "webhook_service"
            ].handle  # la confirmación tardía entra por el mismo caso de uso

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        background = None
        if engine is not None and background_enabled():
            background = BackgroundTasks(uow_factory, clock, state["resolver"], state["refund_service"])
            background.start()
        yield
        if background is not None:
            await background.stop()

    app = FastAPI(
        title="Ticketera Virtual - Servicio Payments",
        version="1.0.0",
        description="Servicio Payments de la plataforma de venta de tickets (Arquitectura Hexagonal).",
        lifespan=lifespan,
    )
    app.state.clock, app.state.engine, app.state.gateway = clock, engine, gateway
    for name, value in state.items():
        setattr(app.state, name, value)

    # Middleware transversal: X-Request-ID, traceparent, bitácora HTTP y métricas (ADR 005 & ADR 013)
    app.add_middleware(RequestLoggingMiddleware)
    register_error_handlers(app)
    app.add_api_route("/metrics", metrics_response, methods=["GET"], include_in_schema=False)
    app.include_router(health.router)
    app.include_router(payments.router)
    app.include_router(webhooks.router)
    return app


app = create_app()

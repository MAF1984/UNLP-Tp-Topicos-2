import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ticketing_app.application.availability_cache import AvailabilityCacheInvalidator
from ticketing_app.application.availability_service import AvailabilityService
from ticketing_app.application.catalog_events_handler import CatalogEventsHandler
from ticketing_app.application.expiration_service import ExpirationService
from ticketing_app.application.hold_service import HoldService
from ticketing_app.application.order_service import OrderService
from ticketing_app.application.payment_events_handler import PaymentEventsHandler
from ticketing_app.application.payment_retry_service import PaymentRetryService
from ticketing_app.application.ports import AdmissionVerifier, Clock, PaymentsClient, TokenVerifierPort
from ticketing_app.application.read_through import ReadThrough
from ticketing_app.application.refund_service import RefundService
from ticketing_app.infrastructure.adapters.admission_verifier import JWKSAdmissionVerifier
from ticketing_app.infrastructure.adapters.circuit_breaker import CircuitBreaker, CircuitBreakerPaymentsClient
from ticketing_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from ticketing_app.infrastructure.adapters.payments_http_client import PaymentsHttpClient
from ticketing_app.infrastructure.adapters.postgres.availability import PostgresAvailabilityReader
from ticketing_app.infrastructure.adapters.postgres.idempotency import PostgresIdempotencyStore
from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork
from ticketing_app.infrastructure.adapters.system_clock import SystemClock
from ticketing_app.infrastructure.api.errors import register_error_handlers
from ticketing_app.infrastructure.api.middlewares.cache_control import PurchaseCacheControlMiddleware
from ticketing_app.infrastructure.api.middlewares.request_logging import (
    RequestLoggingMiddleware,
    metrics_response,
    record_refund_metric,
)
from ticketing_app.infrastructure.api.routes import availability, health, holds, orders, refunds
from ticketing_app.infrastructure.background import BackgroundTasks, background_enabled
from ticketing_app.infrastructure.cache import factory as cache_factory
from ticketing_app.infrastructure.cache.config import CacheSettings
from ticketing_app.infrastructure.cache.metrics import PrometheusCacheObserver
from ticketing_app.infrastructure.payments_settings import PaymentsClientSettings

SERVICE_SCHEMA = "ticketing"


def _default_engine() -> AsyncEngine:
    """Motor del runtime: rol limitado al esquema ticketing (DATABASE_URL, ADR 001). No se conecta hasta usarse."""
    return create_async_engine(
        os.environ["DATABASE_URL"],
        pool_size=int(os.getenv("DB_POOL_SIZE", "20")),
        max_overflow=0,
        connect_args={"server_settings": {"search_path": SERVICE_SCHEMA}},
    )


def create_app(
    clock: Clock | None = None,
    token_verifier: TokenVerifierPort | None = None,
    engine: AsyncEngine | None = None,
    payments_client: PaymentsClient | None = None,
    read_through: ReadThrough | None = None,
    cache_settings: CacheSettings | None = None,
    admission_verifier: AdmissionVerifier | None = None,
) -> FastAPI:
    """Fábrica de la app: los puertos se inyectan (adaptadores reales en runtime, fakes en tests)."""
    clock = clock or SystemClock()
    if engine is None and os.getenv("DATABASE_URL"):
        engine = _default_engine()
    owned_http_client = None
    if payments_client is None:  # runtime: cliente HTTP de Payments decorado con el Circuit Breaker (D8)
        settings = PaymentsClientSettings.from_env()
        owned_http_client = PaymentsHttpClient(settings.base_url, settings.call_timeout_s, settings.max_connections)
        payments_client = CircuitBreakerPaymentsClient(owned_http_client, CircuitBreaker(settings.breaker, clock))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        background = None
        if engine is not None and background_enabled():  # relay, reintento de pagos, expiración y consumidor
            background = BackgroundTasks(
                lambda: PostgresUnitOfWork(engine, clock), clock,
                app.state.payment_retry_service, app.state.expiration_service, app.state.payment_events_handler,
                app.state.catalog_events_handler,
            )
            background.start()
        yield
        if background is not None:
            await background.stop()
        if owned_http_client is not None:
            await owned_http_client.aclose()

    app = FastAPI(
        title="Ticketera Virtual - Servicio Ticketing",
        version="1.0.0",
        description="Servicio Ticketing de la plataforma de venta de tickets (Arquitectura Hexagonal).",
        lifespan=lifespan,
    )
    app.state.clock = clock
    app.state.token_verifier = token_verifier or JWKSVerifier(
        issuer=os.getenv("JWT_ISSUER", "ticketera-identity"), audience=os.getenv("JWT_AUDIENCE", "ticketera-api")
    )
    app.state.engine = engine
    app.state.payments_client = payments_client  # lo usa OrderService (tarea 10.2)
    if engine is not None:
        app.state.hold_service = HoldService(
            uow_factory=lambda: PostgresUnitOfWork(engine, clock),
            clock=clock,
            admission=admission_verifier or JWKSAdmissionVerifier(),
        )
        app.state.idempotency_store = PostgresIdempotencyStore(engine)  # begin/release en su propia transacción
        uow_factory = lambda: PostgresUnitOfWork(engine, clock)  # noqa: E731
        app.state.order_service = OrderService(uow_factory=uow_factory, payments=payments_client, clock=clock)
        app.state.payment_retry_service = PaymentRetryService(uow_factory, payments_client, clock)
        cache_settings = cache_settings or cache_factory.get_settings()
        read_through = read_through or cache_factory.get_read_through()
        invalidator = None
        if cache_settings.enabled:
            invalidator = AvailabilityCacheInvalidator(read_through.cache, PrometheusCacheObserver())
        app.state.refund_service = RefundService(
            uow_factory=uow_factory,
            clock=clock,
            min_hours_before_event=float(os.getenv("REFUND_MIN_HOURS_BEFORE_EVENT", "48")),
            on_metric=record_refund_metric,
        )
        app.state.payment_events_handler = PaymentEventsHandler(
            uow_factory,
            clock,
            availability_invalidator=invalidator,
            on_refund_metric=record_refund_metric,
        )
        app.state.catalog_events_handler = CatalogEventsHandler(
            invalidator,
            clock=clock,
            cancel_batch_size=int(os.getenv("REFUND_CANCEL_BATCH_SIZE", "100")),
        )
        app.state.availability_service = AvailabilityService(
            PostgresAvailabilityReader(engine),
            clock,
            read_through,
            ttl_s=cache_settings.availability_ttl_s,
            grace_s=cache_settings.grace_s,
        )
        app.state.expiration_service = ExpirationService(uow_factory, clock)

    # Middleware transversal: X-Request-ID, traceparent, bitácora HTTP y métricas (ADR 005 & ADR 013)
    app.add_middleware(PurchaseCacheControlMiddleware)
    app.add_middleware(RequestLoggingMiddleware)
    register_error_handlers(app)
    app.add_api_route("/metrics", metrics_response, methods=["GET"], include_in_schema=False)
    app.include_router(health.router)
    app.include_router(holds.router)
    app.include_router(orders.router)
    app.include_router(refunds.router)
    app.include_router(availability.router)
    return app


app = create_app()

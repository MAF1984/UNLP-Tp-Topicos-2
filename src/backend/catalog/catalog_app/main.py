from contextlib import asynccontextmanager

from fastapi import FastAPI

from catalog_app.application.cache_invalidation import CacheInvalidationHandler
from catalog_app.application.ports import TokenVerifierPort
from catalog_app.infrastructure.api.dependencies import set_token_verifier
from catalog_app.infrastructure.api.errors import register_exception_handlers
from catalog_app.infrastructure.api.middlewares.request_logging import (
    RequestLoggingMiddleware,
    metrics_response,
)
from catalog_app.infrastructure.api.routes import events, health
from catalog_app.infrastructure.background import BackgroundTasks, background_enabled
from catalog_app.infrastructure.cache import factory as cache_factory
from catalog_app.infrastructure.cache.metrics import PrometheusCacheObserver
from catalog_app.infrastructure.db.relay import PostgresRelayUnitOfWork
from catalog_app.infrastructure.db.session import get_session_factory
from catalog_app.infrastructure.security.jwks_verifier import CatalogJWKSVerifier


def _invalidation_handler() -> CacheInvalidationHandler | None:
    """Con la caché desactivada no hay nada que invalidar: no se declara la cola ni se consume."""
    if not cache_factory.get_settings().enabled:
        return None
    return CacheInvalidationHandler(cache_factory.get_read_through().cache, PrometheusCacheObserver())


def create_app(
    *,
    token_verifier: TokenVerifierPort | None = None,
) -> FastAPI:
    set_token_verifier(token_verifier or CatalogJWKSVerifier())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        background = None
        if background_enabled():  # relay del outbox; sin el flag no se abre conexión con el broker
            uow_factory = getattr(app.state, "relay_uow_factory", None) or (
                lambda: PostgresRelayUnitOfWork(get_session_factory())
            )
            background = BackgroundTasks(uow_factory, invalidation_handler=_invalidation_handler())
            background.start()
        yield
        if background is not None:
            await background.stop()

    application = FastAPI(
        lifespan=lifespan,
        title="Ticketera Virtual - Catalog Service",
        version="1.0.0",
        description="Microservicio de catálogo de eventos e inventario base (ADR 011 rev. 2).",
    )
    application.add_middleware(RequestLoggingMiddleware)
    register_exception_handlers(application)
    application.add_api_route("/metrics", metrics_response, methods=["GET"], include_in_schema=False)
    application.include_router(health.router)
    application.include_router(events.router)
    return application


app = create_app()

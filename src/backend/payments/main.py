from fastapi import FastAPI

from app.application.ports import Clock
from app.infrastructure.adapters.system_clock import SystemClock
from app.infrastructure.api.middlewares.request_logging import RequestLoggingMiddleware
from app.infrastructure.api.routes import health


def create_app(clock: Clock | None = None) -> FastAPI:
    """Fábrica de la app: los puertos se inyectan (adaptadores reales en runtime, fakes en tests)."""
    app = FastAPI(
        title="Ticketera Virtual - Servicio Payments",
        version="1.0.0",
        description="Servicio Payments de la plataforma de venta de tickets (Arquitectura Hexagonal).",
    )
    app.state.clock = clock or SystemClock()

    # Middleware transversal: X-Request-ID y bitácora HTTP (ADR 005)
    app.add_middleware(RequestLoggingMiddleware)

    # Routers
    app.include_router(health.router)
    return app


app = create_app()

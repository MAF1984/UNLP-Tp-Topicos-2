"""Punto de entrada FastAPI del Waiting Room (ADR 003 rev. 3)."""

import os
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from redis.asyncio import Redis

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.event_handlers import CatalogEventsHandler, OrderEventsHandler
from waiting_room_app.application.ports import TokenSigner
from waiting_room_app.application.queue_service import QueueService
from waiting_room_app.infrastructure.adapters.redis_store import RedisEventDirectory, RedisQueueStore
from waiting_room_app.infrastructure.api.errors import register_error_handlers
from waiting_room_app.infrastructure.api.middlewares.request_logging import request_context
from waiting_room_app.infrastructure.api.routes.queue import router as queue_router
from waiting_room_app.infrastructure.background import AdmissionLoop
from waiting_room_app.infrastructure.clock import SystemClock
from waiting_room_app.infrastructure.config import amqp_url, redis_url, settings_from_env
from waiting_room_app.infrastructure.messaging.workers import MessagingWorkers
from waiting_room_app.infrastructure.metrics import Metrics
from waiting_room_app.infrastructure.security.admission_tokens import AdmissionTokenSigner
from waiting_room_app.infrastructure.security.identity_verifier import IdentityJWKSVerifier


def create_app(
    *,
    queue_service: QueueService | None = None,
    signer: TokenSigner | None = None,
    token_verifier: IdentityJWKSVerifier | None = None,
    queue_health: Callable[[], Awaitable[bool]] | None = None,
    enable_lifespan: bool = True,
) -> FastAPI:
    metrics = Metrics()
    redis_client: Redis | None = None
    loop: AdmissionLoop | None = None
    workers: MessagingWorkers | None = None
    signer = signer or AdmissionTokenSigner.from_env(os.environ)

    if queue_service is None:
        redis_client = Redis.from_url(
            redis_url(), decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5
        )
        store, directory = RedisQueueStore(redis_client), RedisEventDirectory(redis_client)
        clock, settings = SystemClock(), settings_from_env()
        queue_service = QueueService(
            store=store, directory=directory, signer=signer, clock=clock, settings=settings, rng=random.random
        )
        controller = AdmissionController(
            store=store, directory=directory, signer=signer, clock=clock, settings=settings
        )
        loop = AdmissionLoop(controller, store, directory, metrics)
        workers = MessagingWorkers(amqp_url(), CatalogEventsHandler(directory), OrderEventsHandler(store))

        async def ping_redis() -> bool:
            try:
                return bool(await redis_client.ping())
            except Exception:
                return False

        queue_health = queue_health or ping_redis

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if enable_lifespan and loop is not None:
            loop.start()
            if workers is not None:
                workers.start()
        try:
            yield
        finally:
            if loop is not None:
                await loop.stop()
            if workers is not None:
                await workers.stop()
            if redis_client is not None:
                await redis_client.aclose()

    app = FastAPI(title="Waiting Room Service", version="1.0.0", lifespan=lifespan)
    app.state.queue_service = queue_service
    app.state.signer = signer
    app.state.token_verifier = token_verifier or IdentityJWKSVerifier()
    app.state.metrics = metrics
    app.middleware("http")(request_context)
    register_error_handlers(app)
    app.include_router(queue_router)

    @app.get("/health", tags=["Health"])
    async def health() -> dict:
        ok = await queue_health() if queue_health is not None else True
        return {
            "status": "ok" if ok else "degraded",
            "service": "waiting-room",
            "checks": {"redis_queue": "ok" if ok else "error"},
        }

    @app.get("/.well-known/jwks.json", tags=["Admission"])
    async def jwks() -> dict:
        return app.state.signer.jwks()

    @app.get("/metrics", include_in_schema=False)
    async def prometheus() -> Response:
        return Response(metrics.render(), media_type="text/plain; version=0.0.4")

    return app


def __getattr__(name: str):
    """`app` se crea al pedirlo (uvicorn), no al importar el módulo: así los tests no necesitan clave."""
    if name == "app":
        return create_app()
    raise AttributeError(name)

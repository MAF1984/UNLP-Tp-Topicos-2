"""Punto de entrada FastAPI de Recommendation Service (ADR 007 rev. 2)."""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import sqlalchemy as sa
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from recommendation_app.application.copurchase_job import CoPurchaseJob
from recommendation_app.application.ingestion_service import IngestionService
from recommendation_app.application.ports import (
    EmbeddingPort,
    LLMRerankerPort,
    RecoCachePort,
    RecoUnitOfWork,
    TokenVerifierPort,
)
from recommendation_app.application.preference_service import PreferenceService
from recommendation_app.application.recommendation_service import RecommendationService
from recommendation_app.infrastructure.adapters.embedding_adapter import (
    GeminiEmbeddingAdapter,
    LocalHashEmbeddingAdapter,
)
from recommendation_app.infrastructure.adapters.jwks_verifier import JWKSVerifier
from recommendation_app.infrastructure.adapters.llm_reranker import GeminiLLMReranker, NoopLLMReranker
from recommendation_app.infrastructure.adapters.rabbitmq_consumer import RabbitMQConsumer
from recommendation_app.infrastructure.adapters.redis_cache import RedisCacheAdapter
from recommendation_app.infrastructure.api.middlewares.request_logging import RequestLoggingMiddleware
from recommendation_app.infrastructure.api.routes.health import router as health_router
from recommendation_app.infrastructure.api.routes.preferences import router as preferences_router
from recommendation_app.infrastructure.api.routes.recommendations import router as recommendations_router
from recommendation_app.infrastructure.background import BackgroundWorkers
from recommendation_app.infrastructure.db.uow import make_uow_factory


def _default_db_url() -> str:
    return (
        os.getenv("RECO_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql+asyncpg://reco_svc:reco_svc_pass@postgres:5432/ticketera_db"
    )


def _default_redis_url() -> str:
    return os.getenv("REDIS_URL") or f"redis://{os.getenv('REDIS_HOST', 'redis')}:{os.getenv('REDIS_PORT', '6379')}/0"


def _default_amqp_url() -> str:
    user = os.getenv("RABBITMQ_USER", "guest")
    pw = os.getenv("RABBITMQ_PASSWORD", "guest")
    host = os.getenv("RABBITMQ_HOST", "rabbitmq")
    port = os.getenv("RABBITMQ_PORT", "5672")
    return os.getenv("RABBITMQ_URL") or f"amqp://{user}:{pw}@{host}:{port}/"


def _build_default_ai_adapters() -> tuple[EmbeddingPort, LLMRerankerPort]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if api_key:
        emb = GeminiEmbeddingAdapter(
            api_key=api_key,
            model=os.getenv("GEMINI_EMBEDDING_MODEL", "text-embedding-004"),
        )
        llm = GeminiLLMReranker(
            api_key=api_key,
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            timeout_s=float(os.getenv("GEMINI_TIMEOUT_S", "2.5")),
        )
        return emb, llm
    return LocalHashEmbeddingAdapter(), NoopLLMReranker()


def create_app(
    *,
    uow_factory: Callable[[], RecoUnitOfWork] | None = None,
    embedding_port: EmbeddingPort | None = None,
    llm_reranker: LLMRerankerPort | None = None,
    cache: RecoCachePort | None = None,
    token_verifier: TokenVerifierPort | None = None,
    enable_lifespan: bool = True,
) -> FastAPI:
    engine: AsyncEngine | None = None
    redis_client: Redis | None = None

    if uow_factory is None:
        engine = create_async_engine(_default_db_url(), pool_pre_ping=True)
        uow_factory = make_uow_factory(engine)

    default_emb, default_llm = _build_default_ai_adapters()
    emb_adapter = embedding_port or default_emb
    llm_adapter = llm_reranker or default_llm

    if cache is None and enable_lifespan:
        redis_client = Redis.from_url(_default_redis_url(), decode_responses=True)
        cache = RedisCacheAdapter(redis_client)

    verifier = token_verifier or JWKSVerifier(
        jwks_url=os.getenv("IDENTITY_JWKS_URL", "http://identity:8001/.well-known/jwks.json"),
        issuer=os.getenv("JWT_ISSUER", "ticketera-identity"),
        audience=os.getenv("JWT_AUDIENCE", "ticketera-api"),
    )

    reco_service = RecommendationService(
        uow_factory=uow_factory,
        embedding_port=emb_adapter,
        llm_reranker=llm_adapter,
        cache=cache,
    )
    pref_service = PreferenceService(uow_factory=uow_factory, cache=cache)
    ingestion_service = IngestionService(uow_factory=uow_factory, embedding_port=emb_adapter, cache=cache)
    copurchase_job = CoPurchaseJob(uow_factory=uow_factory)

    async def _health_checker() -> dict[str, str]:
        checks: dict[str, str] = {}
        if engine is not None:
            try:
                async with engine.connect() as conn:
                    await conn.execute(sa.text("SELECT 1"))
                checks["postgres"] = "ok"
            except Exception:
                checks["postgres"] = "error"
        return checks

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        workers: BackgroundWorkers | None = None
        if enable_lifespan:
            consumer = RabbitMQConsumer(_default_amqp_url(), ingestion_service)
            workers = BackgroundWorkers(consumer=consumer, copurchase_job=copurchase_job)
            await workers.start()
        try:
            yield
        finally:
            if workers is not None:
                await workers.stop()
            if redis_client is not None:
                await redis_client.aclose()
            if engine is not None:
                await engine.dispose()

    app = FastAPI(title="ByteTicket Recommendation Service", version="0.1.0", lifespan=lifespan)
    app.state.recommendation_service = reco_service
    app.state.preference_service = pref_service
    app.state.ingestion_service = ingestion_service
    app.state.token_verifier = verifier
    app.state.health_checker = _health_checker

    app.add_middleware(RequestLoggingMiddleware)
    app.include_router(health_router)
    app.include_router(recommendations_router)
    app.include_router(preferences_router)
    return app


app = create_app(enable_lifespan=os.getenv("RECO_DISABLE_LIFESPAN", "").lower() != "true")

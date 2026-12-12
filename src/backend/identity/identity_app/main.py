import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from identity_app.application.bootstrap import bootstrap_initial_admin
from identity_app.infrastructure.api.dependencies import set_key_manager
from identity_app.infrastructure.api.errors import register_exception_handlers
from identity_app.infrastructure.api.middlewares.request_logging import (
    RequestLoggingMiddleware,
    metrics_response,
)
from identity_app.infrastructure.api.routes import admin, auth
from identity_app.infrastructure.db.repositories import PostgresUserRepository
from identity_app.infrastructure.db.session import get_session_factory
from identity_app.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from identity_app.infrastructure.security.jwt_keys import JWTKeyManager


def create_app(
    key_manager: JWTKeyManager | None = None,
    *,
    enable_lifespan: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        km = key_manager or JWTKeyManager.from_env()
        set_key_manager(km)
        factory = get_session_factory()
        async with factory() as session:
            await bootstrap_initial_admin(
                user_repo=PostgresUserRepository(session),
                hasher=Argon2PasswordHasher(),
                email=os.getenv("BOOTSTRAP_ADMIN_EMAIL"),
                password=os.getenv("BOOTSTRAP_ADMIN_PASSWORD"),
            )
            await session.commit()
        yield

    if key_manager is not None:
        set_key_manager(key_manager)

    application = FastAPI(
        title="Ticketera Virtual - Identity Service",
        version="1.0.0",
        description="Microservicio de identidad, autenticación JWT ES256 y administración de roles.",
        lifespan=lifespan if enable_lifespan else None,
    )
    application.add_middleware(RequestLoggingMiddleware)
    register_exception_handlers(application)
    application.add_api_route("/metrics", metrics_response, methods=["GET"], include_in_schema=False)
    application.include_router(auth.router)
    application.include_router(admin.router)
    return application


app = create_app()

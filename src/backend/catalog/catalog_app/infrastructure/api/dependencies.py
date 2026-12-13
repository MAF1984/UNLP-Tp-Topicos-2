from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.application.ports import TokenVerifierPort
from catalog_app.application.read_through import ReadThrough
from catalog_app.application.search import EventSearchService
from catalog_app.domain.entities import Actor, Role
from catalog_app.domain.exceptions import (
    AuthUnavailableError,
    ForbiddenRoleError,
    UnauthenticatedError,
)
from catalog_app.infrastructure.cache import factory as cache_factory
from catalog_app.infrastructure.cache.config import CacheSettings
from catalog_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresEventRepository,
    PostgresOutboxRepository,
    PostgresSectionRepository,
)
from catalog_app.infrastructure.db.search import PostgresEventSearch
from catalog_app.infrastructure.db.session import get_db_session, get_session_factory
from catalog_app.infrastructure.security.jwks_verifier import CatalogJWKSVerifier

_verifier: TokenVerifierPort | None = None


def set_token_verifier(verifier: TokenVerifierPort) -> None:
    global _verifier
    _verifier = verifier


def get_token_verifier() -> TokenVerifierPort:
    global _verifier
    if _verifier is None:
        _verifier = CatalogJWKSVerifier()
    return _verifier


def get_event_service(
    session: AsyncSession = Depends(get_db_session),
) -> EventService:
    return EventService(
        event_repo=PostgresEventRepository(session),
        section_repo=PostgresSectionRepository(session),
        audit_log=PostgresAuditLogRepository(session),
        outbox=PostgresOutboxRepository(session),
    )


def get_inventory_service(
    session: AsyncSession = Depends(get_db_session),
) -> InventoryService:
    return InventoryService(
        event_repo=PostgresEventRepository(session),
        section_repo=PostgresSectionRepository(session),
        audit_log=PostgresAuditLogRepository(session),
        outbox=PostgresOutboxRepository(session),
    )


async def get_current_actor(
    request: Request,
    verifier: TokenVerifierPort = Depends(get_token_verifier),
) -> Actor:
    """Valida JWT directamente (defensa en profundidad) e ignora headers X-User-*."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise UnauthenticatedError("Token de acceso requerido.")
    token = auth_header[7:].strip()
    if not token:
        raise UnauthenticatedError("Token de acceso requerido.")
    return await verifier.verify(token)


async def get_optional_actor(
    request: Request,
    verifier: TokenVerifierPort = Depends(get_token_verifier),
) -> Actor | None:
    """En rutas públicas tolera Authorization ausente o inválido como anónimo."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    try:
        return await verifier.verify(token)
    except (UnauthenticatedError, AuthUnavailableError):
        return None


def require_manager_actor(
    actor: Actor = Depends(get_current_actor),
) -> Actor:
    if actor.role not in (Role.ADMIN, Role.EVENT_OWNER):
        raise ForbiddenRoleError("Solo event_owner o admin pueden realizar esta operación.")
    return actor


def get_read_through() -> ReadThrough:
    """Caché look-aside del proceso (una instancia: el single-flight es por instancia)."""
    return cache_factory.get_read_through()


def get_cache_settings() -> CacheSettings:
    return cache_factory.get_settings()


class ReadServices:
    """Servicios de lectura con sesión propia, para las cargas de la caché.

    Una carga puede ejecutarse fuera de la solicitud que la originó (single-flight compartido o renovación en
    segundo plano), así que no puede usar la sesión de esa solicitud, que se cierra al terminar."""

    @asynccontextmanager
    async def open(self) -> AsyncIterator[tuple[EventService, InventoryService]]:
        async with get_session_factory()() as session:
            event_repo, section_repo = PostgresEventRepository(session), PostgresSectionRepository(session)
            audit, outbox = PostgresAuditLogRepository(session), PostgresOutboxRepository(session)
            yield (
                EventService(event_repo=event_repo, section_repo=section_repo, audit_log=audit, outbox=outbox),
                InventoryService(event_repo=event_repo, section_repo=section_repo, audit_log=audit, outbox=outbox),
            )

    @asynccontextmanager
    async def open_search(self) -> AsyncIterator[EventSearchService]:
        async with get_session_factory()() as session:
            yield EventSearchService(search_port=PostgresEventSearch(session))


def get_read_services() -> ReadServices:
    return ReadServices()

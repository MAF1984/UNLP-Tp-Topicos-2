from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.application.ports import TokenVerifierPort
from catalog_app.domain.entities import Actor, Role
from catalog_app.domain.exceptions import (
    AuthUnavailableError,
    ForbiddenRoleError,
    UnauthenticatedError,
)
from catalog_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresEventRepository,
    PostgresOutboxRepository,
    PostgresSectionRepository,
)
from catalog_app.infrastructure.db.session import get_db_session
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

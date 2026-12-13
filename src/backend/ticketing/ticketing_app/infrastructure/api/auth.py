"""Autenticación de las rutas de compra: JWT de Identity validado localmente (ADR 010 rev. 3).

Los headers `X-User-*` se ignoran por completo: la identidad sale únicamente del token.
"""

from starlette.requests import Request

from ticketing_app.domain.errors import Forbidden, Unauthenticated
from ticketing_app.domain.identity import Identity, Role


async def authenticated(request: Request) -> Identity:
    """Valida localmente el JWT de Identity (401 si falta o es inválido)."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthenticated()
    return await request.app.state.token_verifier.verify(token.strip())


async def require_roles(request: Request, *roles: Role) -> Identity:
    """Exige un JWT válido cuyo rol esté dentro de `roles` (defensa en profundidad, 403 si no coincide)."""
    identity = await authenticated(request)
    if identity.role not in roles:
        raise Forbidden()
    return identity


async def purchaser(request: Request) -> Identity:
    """Identidad del cliente que compra: 401 sin token válido, 403 si el rol no es `client`."""
    identity = await authenticated(request)
    if not identity.can_purchase:
        raise Forbidden()
    return identity

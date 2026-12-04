"""Autenticación de las rutas de compra: JWT de Identity validado localmente (ADR 010 rev. 3).

Los headers `X-User-*` se ignoran por completo: la identidad sale únicamente del token.
"""

from starlette.requests import Request

from ticketing_app.domain.errors import Forbidden, Unauthenticated
from ticketing_app.domain.identity import Identity


async def purchaser(request: Request) -> Identity:
    """Identidad del cliente que compra: 401 sin token válido, 403 si el rol no es `client`."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthenticated()
    identity = await request.app.state.token_verifier.verify(token.strip())
    if not identity.can_purchase:
        raise Forbidden()
    return identity

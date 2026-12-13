from starlette.requests import Request

from waiting_room_app.domain.errors import ForbiddenRole, Unauthenticated
from waiting_room_app.domain.models import Principal


async def client_principal(request: Request) -> Principal:
    """401 sin JWT válido y 403 si el rol no es `client`; las cabeceras `X-User-*` no se leen."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthenticated("Token de acceso requerido.")
    principal = await request.app.state.token_verifier.verify(token.strip())
    if not principal.is_client:
        raise ForbiddenRole("Solo el rol client puede usar la sala de espera.")
    return principal

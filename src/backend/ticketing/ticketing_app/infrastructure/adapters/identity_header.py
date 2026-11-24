import uuid

from starlette.requests import Request

from ticketing_app.application.ports import IdentityPort
from ticketing_app.domain.errors import Unauthenticated
from ticketing_app.domain.identity import Identity, Role


class HeaderIdentityAdapter(IdentityPort):
    """Identidad del runtime (D2): el Gateway valida el JWT y propaga X-User-Id y X-User-Role.

    Falta o formato inválido => Unauthenticated (401). Ticketing no publica puertos al host, así que solo el
    Gateway puede llegar a este servicio; reemplazar el adaptador por validación JWT local no toca el dominio.
    """

    def current(self, request: Request) -> Identity:
        user_id = request.headers.get("X-User-Id")
        role = request.headers.get("X-User-Role")
        if not user_id or not role:
            raise Unauthenticated()
        try:
            uuid.UUID(user_id)
            return Identity(user_id=user_id, role=Role(role))
        except ValueError as error:
            raise Unauthenticated() from error

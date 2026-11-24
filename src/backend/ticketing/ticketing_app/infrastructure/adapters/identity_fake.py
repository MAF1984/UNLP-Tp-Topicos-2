from starlette.requests import Request

from ticketing_app.application.ports import IdentityPort
from ticketing_app.domain.identity import Identity, Role


class FakeIdentityAdapter(IdentityPort):
    """Identidad configurable sin headers ni JWT (tests y desarrollo, D2).

    El contrato real con Identity está pendiente de confirmar: cuando exista,
    se reemplaza este adaptador sin tocar dominio ni casos de uso.
    """

    def __init__(self, user_id: str = "00000000-0000-0000-0000-000000000001", role: Role = Role.CUSTOMER):
        self._identity = Identity(user_id=user_id, role=role)

    def set(self, user_id: str, role: Role = Role.CUSTOMER) -> None:
        self._identity = Identity(user_id=user_id, role=role)

    def current(self, request: Request) -> Identity:
        return self._identity

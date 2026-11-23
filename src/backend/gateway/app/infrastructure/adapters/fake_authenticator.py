from app.application.ports import AuthenticatorPort
from app.domain.models import Identity


class FakeAuthenticator(AuthenticatorPort):
    """Devuelve siempre la identidad configurada (tests): no mira el header."""

    def __init__(self, identity: Identity):
        self._identity = identity

    def authenticate(self, authorization: str | None) -> Identity:
        return self._identity

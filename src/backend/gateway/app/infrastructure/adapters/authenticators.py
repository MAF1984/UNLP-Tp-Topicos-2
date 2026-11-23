import logging
import uuid

from app.application.ports import AuthenticatorPort
from app.domain.errors import Unauthenticated
from app.domain.models import Identity, Role


logger = logging.getLogger("gateway.auth")
if not logger.handlers:  # al importar la app todavía no hay logging configurado: sin handler se pierde el nivel
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger.addHandler(_handler)


class DenyAllAuthenticator(AuthenticatorPort):
    """Por defecto el Gateway falla cerrado: todavía no hay validación de JWT (la entrega Identity, ADR 010)."""

    def authenticate(self, authorization: str | None) -> Identity:
        raise Unauthenticated("La autenticación no está habilitada (GATEWAY_AUTH_MODE=none)")


class DevBearerAuthenticator(AuthenticatorPort):
    """SOLO desarrollo (GATEWAY_AUTH_MODE=dev): acepta `Authorization: Bearer dev:<uuid>:<ROL>` sin validar firma.
    Permite probar el ruteo y la identidad reescrita de punta a punta hasta que Identity entregue el JWT."""

    def authenticate(self, authorization: str | None) -> Identity:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer":
            raise Unauthenticated()
        parts = token.split(":")
        if len(parts) != 3 or parts[0] != "dev":
            raise Unauthenticated()
        try:
            uuid.UUID(parts[1])
            return Identity(parts[1], Role(parts[2]))
        except ValueError as error:
            raise Unauthenticated() from error


def build_authenticator(mode: str | None) -> AuthenticatorPort:
    """`none` (por defecto) rechaza todo; `dev` acepta el bearer de desarrollo; `jwt` llegará con Identity."""
    if mode in (None, "", "none"):
        return DenyAllAuthenticator()
    if mode == "dev":
        logger.warning(
            "GATEWAY_AUTH_MODE=dev: el Gateway acepta 'Bearer dev:<uuid>:<ROL>' SIN validar firma. "
            "SOLO desarrollo: no usar en un entorno expuesto."
        )
        return DevBearerAuthenticator()
    raise ValueError(f"GATEWAY_AUTH_MODE inválido: {mode!r} (opciones: none, dev)")

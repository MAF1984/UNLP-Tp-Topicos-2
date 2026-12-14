from abc import ABC, abstractmethod
from dataclasses import dataclass

from gateway_app.domain.auth_models import AuthenticatedUser
from gateway_app.domain.models import ComponentStatus


class InfrastructureHealthPort(ABC):
    """Puerto de salida para sondear componentes de infraestructura y servicios."""

    @abstractmethod
    async def check_postgres(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_redis(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_rabbitmq(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_identity(self) -> ComponentStatus:
        pass


class TokenVerifierPort(ABC):
    """Puerto de salida para verificar JWT de forma local/stateless."""

    @abstractmethod
    async def verify(self, token: str) -> AuthenticatedUser:
        pass


@dataclass(frozen=True)
class ProxyResponse:
    status_code: int
    content: bytes
    headers: dict[str, str]


class UpstreamProxyPort(ABC):
    """Puerto de salida para reenviar solicitudes HTTP a microservicios internos."""

    @abstractmethod
    async def forward(
        self,
        upstream: str,
        method: str,
        path: str,
        query: str,
        headers: dict[str, str],
        body: bytes,
    ) -> ProxyResponse:
        pass

    async def aclose(self) -> None:  # noqa: B027 - gancho opcional: un puerto sin recursos no tiene nada que cerrar
        """Libera los recursos del adaptador (conexiones persistentes) al apagar el Gateway."""

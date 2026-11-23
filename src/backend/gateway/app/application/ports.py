from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.domain.models import ComponentStatus, Identity


class InfrastructureHealthPort(ABC):
    """Puerto de salida para sondear componentes de infraestructura."""

    @abstractmethod
    async def check_postgres(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_redis(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_rabbitmq(self) -> ComponentStatus:
        pass


class AuthenticatorPort(ABC):
    """Resuelve la identidad desde el header `Authorization`. Hoy no hay validación de JWT (la entrega Identity,
    ADR 010): el adaptador por defecto rechaza todo y existe uno de desarrollo; reemplazarlo no toca el resto."""

    @abstractmethod
    def authenticate(self, authorization: str | None) -> Identity:
        """Devuelve la identidad o lanza Unauthenticated."""


@dataclass(frozen=True)
class UpstreamRequest:
    method: str
    path: str  # ruta con su query string, tal como se reenvía
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True)
class UpstreamResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


class UpstreamPort(ABC):
    """Servicio de destino (Ticketing). Lanza UpstreamUnavailable o UpstreamTimeout si no responde."""

    @abstractmethod
    async def forward(self, request: UpstreamRequest) -> UpstreamResponse: ...

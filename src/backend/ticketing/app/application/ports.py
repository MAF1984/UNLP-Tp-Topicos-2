from abc import ABC, abstractmethod
from datetime import datetime

from starlette.requests import Request

from app.domain.identity import Identity
from app.domain.models import ComponentStatus


class InfrastructureHealthPort(ABC):
    """Puerto de salida para sondear componentes de infraestructura."""

    @abstractmethod
    async def check_postgres(self) -> ComponentStatus:
        pass

    @abstractmethod
    async def check_rabbitmq(self) -> ComponentStatus:
        pass


class Clock(ABC):
    """Puerto de tiempo inyectable: el dominio nunca llama a datetime.now() directamente."""

    @abstractmethod
    def now(self) -> datetime:
        """Instante actual, con zona horaria UTC."""


class IdentityPort(ABC):
    """Puerto de identidad (D2). El runtime lo implementará leyendo los headers del Gateway."""

    @abstractmethod
    def current(self, request: Request) -> Identity:
        """Identidad del request; lanza error de autenticación si no hay."""

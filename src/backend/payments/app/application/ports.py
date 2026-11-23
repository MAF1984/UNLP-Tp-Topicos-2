from abc import ABC, abstractmethod
from datetime import datetime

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

import asyncio

from gateway_app.application.ports import InfrastructureHealthPort
from gateway_app.domain.models import ComponentStatus, HealthReport


class HealthService:
    """Caso de uso de verificación de salud del sistema (Arquitectura Hexagonal)."""

    def __init__(self, adapter: InfrastructureHealthPort):
        self._adapter = adapter

    async def get_system_health(self) -> HealthReport:
        results = await asyncio.gather(
            self._adapter.check_postgres(),
            self._adapter.check_redis(),
            self._adapter.check_rabbitmq(),
            self._adapter.check_identity(),
            return_exceptions=True,
        )

        names = ["postgres", "redis", "rabbitmq", "identity"]
        critical = {"postgres", "redis", "rabbitmq"}
        components: dict[str, ComponentStatus] = {}

        critical_ok = True
        info_ok = True

        for name, res in zip(names, results):
            if isinstance(res, Exception):
                comp = ComponentStatus(name=name, healthy=False, error=str(res))
            elif isinstance(res, ComponentStatus):
                comp = res
            else:
                comp = ComponentStatus(name=name, healthy=False, error="Unknown result")
            components[name] = comp
            if not comp.healthy:
                if name in critical:
                    critical_ok = False
                else:
                    info_ok = False

        if not critical_ok:
            status_str = "unhealthy"
        elif not info_ok:
            status_str = "degraded"
        else:
            status_str = "healthy"
        return HealthReport(status=status_str, components=components)

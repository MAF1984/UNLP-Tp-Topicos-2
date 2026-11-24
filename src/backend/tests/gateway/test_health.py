import pytest
from gateway_app.application.health_service import HealthService
from gateway_app.application.ports import InfrastructureHealthPort
from gateway_app.domain.models import ComponentStatus
from gateway_app.infrastructure.api.routes import health
from gateway_app.main import app
from httpx import ASGITransport, AsyncClient


class _MockInfraAdapter(InfrastructureHealthPort):
    def __init__(self, pg=True, redis=True, rabbit=True, identity=True):
        self._pg = pg
        self._redis = redis
        self._rabbit = rabbit
        self._identity = identity

    async def check_postgres(self) -> ComponentStatus:
        return ComponentStatus(
            name="postgres",
            healthy=self._pg,
            latency_ms=1.2,
            error=None if self._pg else "Connection timeout",
        )

    async def check_redis(self) -> ComponentStatus:
        return ComponentStatus(name="redis", healthy=self._redis, latency_ms=0.8)

    async def check_rabbitmq(self) -> ComponentStatus:
        return ComponentStatus(name="rabbitmq", healthy=self._rabbit, latency_ms=1.5)

    async def check_identity(self) -> ComponentStatus:
        return ComponentStatus(
            name="identity",
            healthy=self._identity,
            latency_ms=2.0,
            error=None if self._identity else "Identity unreachable",
        )


@pytest.mark.asyncio
async def test_health_check_all_healthy(monkeypatch):
    monkeypatch.setattr(health, "get_health_service", lambda: HealthService(adapter=_MockInfraAdapter()))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["components"]["postgres"]["healthy"] is True
        assert data["components"]["identity"]["healthy"] is True
        assert "X-Request-ID" in response.headers


@pytest.mark.asyncio
async def test_health_check_identity_down_returns_200_degraded(monkeypatch):
    monkeypatch.setattr(
        health, "get_health_service", lambda: HealthService(adapter=_MockInfraAdapter(identity=False))
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "degraded"
        assert data["components"]["identity"]["healthy"] is False


@pytest.mark.asyncio
async def test_health_check_component_failure(monkeypatch):
    monkeypatch.setattr(
        health, "get_health_service", lambda: HealthService(adapter=_MockInfraAdapter(pg=False))
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "unhealthy"
        assert data["components"]["postgres"]["healthy"] is False
        assert "Connection timeout" in data["components"]["postgres"]["error"]


@pytest.mark.asyncio
async def test_request_id_propagation(monkeypatch):
    monkeypatch.setattr(health, "get_health_service", lambda: HealthService(adapter=_MockInfraAdapter()))
    custom_trace_id = "test-custom-trace-uuid-1234"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health", headers={"X-Request-ID": custom_trace_id})
        assert response.headers.get("X-Request-ID") == custom_trace_id

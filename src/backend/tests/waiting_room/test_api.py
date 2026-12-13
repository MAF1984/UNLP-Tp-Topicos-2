"""API del Waiting Room (spec waiting-room-queue): join, posición y salida con auth de Identity, errores y salud."""

import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory
from waiting_room.fakes import FakeClock, FakeTokenSigner, InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.queue_service import QueueService
from waiting_room_app.domain.models import EventInfo
from waiting_room_app.domain.policy import WaitingRoomSettings
from waiting_room_app.infrastructure.security.identity_verifier import IdentityJWKSVerifier
from waiting_room_app.main import create_app

EVENT = str(uuid.uuid4())
URL = f"/waiting-room/events/{EVENT}"


class Env:
    def __init__(self, *, failing_jwks: bool = False) -> None:
        self.jwt = TestJWTFactory()
        self.clock, self.store, self.directory = FakeClock(), InMemoryQueueStore(), InMemoryEventDirectory()
        self.signer = FakeTokenSigner()
        self.settings = WaitingRoomSettings()
        service = QueueService(
            store=self.store, directory=self.directory, signer=self.signer, clock=self.clock,
            settings=self.settings, rng=lambda: 0.5,
        )

        async def fetch() -> dict:
            if failing_jwks:
                raise httpx.ConnectError("identity down")
            return self.jwt.jwks()

        self.controller = AdmissionController(
            store=self.store, directory=self.directory, signer=self.signer, clock=self.clock, settings=self.settings
        )
        self.app = create_app(
            queue_service=service, signer=self.signer, token_verifier=IdentityJWKSVerifier(jwks_fetcher=fetch),
            queue_health=self._health, enable_lifespan=False,
        )

    async def _health(self) -> bool:
        return not self.store.fail

    async def publish(self, *, requires_queue: bool = True, status: str = "PUBLISHED") -> None:
        await self.directory.upsert(EventInfo(EVENT, requires_queue, status, version_ms=1))

    def headers(self, user: str | None = None, role: str = "client") -> dict:
        return {"Authorization": f"Bearer {self.jwt.mint(sub=user or str(uuid.uuid4()), role=role)}"}

    def http(self) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=self.app), base_url="http://wr")


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.mark.asyncio
async def test_join_ubica_al_final_y_devuelve_la_forma_del_contrato(env):
    await env.publish()
    async with env.http() as client:
        for _ in range(2):
            await client.post(f"{URL}/join", headers=env.headers())
        response = await client.post(f"{URL}/join", headers={**env.headers(), "X-Request-ID": "req-7"})

    assert response.status_code == 200 and response.headers["X-Request-ID"] == "req-7"
    assert response.json() == {"status": "WAITING", "position": 3, "ahead": 2, "poll_after_ms": response.json()["poll_after_ms"]}
    assert response.json()["poll_after_ms"] > 0


@pytest.mark.asyncio
async def test_el_join_repetido_conserva_la_posicion(env):
    await env.publish()
    me = env.headers(str(uuid.uuid4()))
    async with env.http() as client:
        await client.post(f"{URL}/join", headers=env.headers())
        first = await client.post(f"{URL}/join", headers=me)
        again = await client.post(f"{URL}/join", headers=me)

    assert first.json()["position"] == again.json()["position"] == 2


@pytest.mark.asyncio
async def test_la_posicion_y_el_admitido_con_su_token(env):
    await env.publish()
    me = env.headers(str(uuid.uuid4()))
    async with env.http() as client:
        await client.post(f"{URL}/join", headers=me)
        waiting = await client.get(f"{URL}/position", headers=me)
        env.clock.advance(1)
        for seen in env.store.seen.values():
            for user in seen:
                seen[user] = env.clock.now_ms()
        await env.controller.run_once()
        env.clock.advance(2)
        admitted = await client.get(f"{URL}/position", headers=me)

    assert waiting.json()["status"] == "WAITING" and waiting.json()["position"] == 1
    body = admitted.json()
    assert body["status"] == "ADMITTED" and body["admission_token"].startswith("token:")
    assert body["expires_at"].endswith("Z") and "position" not in body


@pytest.mark.asyncio
async def test_errores_de_negocio_con_su_codigo(env):
    async with env.http() as client:
        unknown = await client.post(f"{URL}/join", headers=env.headers())
        await env.publish(requires_queue=False)
        no_queue = await client.post(f"{URL}/join", headers=env.headers())
        absent = await client.get(f"{URL}/position", headers=env.headers())

    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "EVENT_NOT_FOUND")
    assert (no_queue.status_code, no_queue.json()["error"]["code"]) == (409, "QUEUE_NOT_REQUIRED")
    assert (absent.status_code, absent.json()["error"]["code"]) == (404, "NOT_IN_QUEUE")


@pytest.mark.asyncio
async def test_un_evento_cancelado_responde_404(env):
    await env.publish(status="CANCELLED")
    async with env.http() as client:
        response = await client.post(f"{URL}/join", headers=env.headers())

    assert response.status_code == 404 and response.json()["error"]["code"] == "EVENT_NOT_FOUND"


@pytest.mark.asyncio
async def test_consultar_demasiado_seguido_responde_429_con_retry_after(env):
    await env.publish()
    me = env.headers(str(uuid.uuid4()))
    async with env.http() as client:
        await client.post(f"{URL}/join", headers=me)
        await client.get(f"{URL}/position", headers=me)
        limited = await client.get(f"{URL}/position", headers=me)

    assert limited.status_code == 429 and limited.json()["error"]["code"] == "TOO_MANY_REQUESTS"
    assert int(limited.headers["Retry-After"]) >= 1


@pytest.mark.asyncio
async def test_salir_responde_204_y_deja_de_estar_en_la_cola(env):
    await env.publish()
    me = env.headers(str(uuid.uuid4()))
    async with env.http() as client:
        await client.post(f"{URL}/join", headers=me)
        left = await client.delete(f"{URL}/position", headers=me)
        env.clock.advance(2)
        after = await client.get(f"{URL}/position", headers=me)

    assert left.status_code == 204 and left.content == b""
    assert after.status_code == 404 and after.json()["error"]["code"] == "NOT_IN_QUEUE"


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [("POST", "/join"), ("GET", "/position"), ("DELETE", "/position")])
async def test_sin_jwt_o_con_otro_rol_responde_401_o_403(env, method, path):
    await env.publish()
    async with env.http() as client:
        anonymous = await client.request(method, f"{URL}{path}")
        spoofed = await client.request(method, f"{URL}{path}", headers={"X-User-Id": str(uuid.uuid4()), "X-User-Role": "client"})
        garbage = await client.request(method, f"{URL}{path}", headers={"Authorization": "Bearer no-es-un-jwt"})
        admin = await client.request(method, f"{URL}{path}", headers=env.headers(role="admin"))
        owner = await client.request(method, f"{URL}{path}", headers=env.headers(role="event_owner"))

    assert [r.status_code for r in (anonymous, spoofed, garbage)] == [401, 401, 401]
    assert anonymous.json()["error"]["code"] == "UNAUTHENTICATED"
    assert [r.status_code for r in (admin, owner)] == [403, 403]
    assert admin.json()["error"]["code"] == "FORBIDDEN_ROLE"


@pytest.mark.asyncio
async def test_si_identity_no_responde_y_no_hay_claves_responde_503():
    env = Env(failing_jwks=True)
    await env.publish()
    async with env.http() as client:
        response = await client.post(f"{URL}/join", headers=env.headers())

    assert response.status_code == 503 and response.json()["error"]["code"] == "AUTH_UNAVAILABLE"


@pytest.mark.asyncio
async def test_con_redis_queue_caido_responde_503_y_el_servicio_sigue_vivo(env):
    await env.publish()
    env.store.fail = True
    async with env.http() as client:
        join = await client.post(f"{URL}/join", headers=env.headers())
        health = await client.get("/health")
        jwks = await client.get("/.well-known/jwks.json")

    assert join.status_code == 503 and join.json()["error"]["code"] == "QUEUE_UNAVAILABLE"
    assert health.status_code == 200 and health.json()["status"] == "degraded"
    assert health.json()["checks"]["redis_queue"] == "error" and jwks.status_code == 200


@pytest.mark.asyncio
async def test_health_ok_y_metricas_expuestas(env):
    await env.publish()
    async with env.http() as client:
        await client.post(f"{URL}/join", headers=env.headers())
        health = await client.get("/health")
        metrics = await client.get("/metrics")

    assert health.json()["status"] == "ok" and health.json()["checks"]["redis_queue"] == "ok"
    for name in ("waiting_room_requests_total", "waiting_room_queue_length", "waiting_room_admitted_total",
                 "waiting_room_active", "waiting_room_abandoned_total"):
        assert name in metrics.text
    assert 'route="join"' in metrics.text and 'status="200"' in metrics.text

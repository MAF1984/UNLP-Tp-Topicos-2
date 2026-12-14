"""redis-queue caído o reiniciado (ADR 003, decisión 8): fail closed con `QueueUnavailable` y posición recuperable."""

import os
import uuid

import pytest
from redis.asyncio import Redis
from waiting_room.fakes import FakeClock, FakeTokenSigner

from waiting_room_app.application.queue_service import QueueService
from waiting_room_app.domain.errors import QueueUnavailable
from waiting_room_app.domain.models import EventInfo
from waiting_room_app.domain.policy import WaitingRoomSettings
from waiting_room_app.infrastructure.adapters.redis_store import RedisEventDirectory, RedisQueueStore

pytestmark = pytest.mark.integration

DEAD_URL = "redis://127.0.0.1:1/0"  # nadie escucha: equivale a redis-queue detenido


def _client(url: str) -> Redis:
    return Redis.from_url(url, decode_responses=True, socket_connect_timeout=0.3, socket_timeout=0.3)


def _live_url() -> str:
    url = os.getenv("WR_REDIS_URL")
    if not url:
        pytest.skip("Requiere redis-queue (WR_REDIS_URL)")
    return url


@pytest.mark.asyncio
async def test_cada_operacion_de_la_cola_responde_queue_unavailable_si_redis_no_responde():
    client = _client(DEAD_URL)
    store, directory = RedisQueueStore(client), RedisEventDirectory(client)
    admit = dict(limit=1, max_active=1, token_ttl_ms=1000, presence_timeout_ms=1000, cycle_ms=900)

    operations = [
        store.join("e", "u", 1),
        store.poll("e", "u", 1, 1000),
        store.leave("e", "u"),
        store.admit("e", 1, **admit),
        store.release("e", "u"),
        store.get_token("e", "u"),
        store.set_token("e", "u", "t", 1000),
        store.stats("e"),
        directory.upsert(EventInfo("e", True, "PUBLISHED", 1)),
        directory.get("e"),
        directory.queue_event_ids(),
    ]
    for operation in operations:
        with pytest.raises(QueueUnavailable):
            await operation
    await client.aclose()


@pytest.mark.asyncio
async def test_el_servicio_propaga_queue_unavailable_en_join_y_posicion():
    client = _client(DEAD_URL)
    service = QueueService(
        store=RedisQueueStore(client), directory=_AlwaysQueued(), signer=FakeTokenSigner(), clock=FakeClock(),
        settings=WaitingRoomSettings(), rng=lambda: 0.5,
    )

    with pytest.raises(QueueUnavailable):
        await service.join("u", "e")
    with pytest.raises(QueueUnavailable):
        await service.position("u", "e")
    await client.aclose()


class _AlwaysQueued(RedisEventDirectory):
    def __init__(self) -> None:  # no usa Redis: el evento siempre tiene cola
        pass

    async def get(self, event_id: str) -> EventInfo | None:
        return EventInfo(event_id, True, "PUBLISHED", 1)


@pytest.mark.asyncio
async def test_una_reconexion_con_otra_instancia_recupera_la_posicion_original():
    url, event = _live_url(), f"test-{uuid.uuid4().hex[:10]}"
    clock = FakeClock()
    first_client = _client(url)
    directory = _AlwaysQueued()

    def service(client: Redis) -> QueueService:
        return QueueService(
            store=RedisQueueStore(client), directory=directory, signer=FakeTokenSigner(), clock=clock,
            settings=WaitingRoomSettings(), rng=lambda: 0.5,
        )

    for user in ("a", "b", "c"):
        await service(first_client).join(user, event)
    await first_client.aclose()  # el proceso "se cae": el estado vive en redis-queue, no en la instancia
    second_client = _client(url)
    clock.advance(20)

    recovered = await service(second_client).position("c", event)

    assert recovered.position == 3 and recovered.ahead == 2
    async for key in second_client.scan_iter(f"wr:*{event}*"):
        await second_client.delete(key)
    await second_client.aclose()

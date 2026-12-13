"""Contrato del `QueueStore` y del `EventDirectory`: lo cumplen el doble en memoria y el adaptador Redis real."""

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from waiting_room.fakes import InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.ports import PollKind
from waiting_room_app.domain.models import EventInfo

NOW = 1_000_000
MIN = 1000
PARAMS = ["memory", pytest.param("redis", marks=pytest.mark.integration)]


def _redis_url() -> str:
    url = os.getenv("WR_REDIS_URL")
    if not url:
        pytest.skip("Requiere redis-queue (WR_REDIS_URL)")
    return url


@pytest_asyncio.fixture(params=PARAMS)
async def backend(request):
    """(store, directory) por implementación; el Redis real usa eventos únicos y se limpia al terminar."""
    if request.param == "memory":
        yield InMemoryQueueStore(), InMemoryEventDirectory()
        return
    from redis.asyncio import Redis

    from waiting_room_app.infrastructure.adapters.redis_store import RedisEventDirectory, RedisQueueStore

    client = Redis.from_url(_redis_url(), decode_responses=True)
    yield RedisQueueStore(client), RedisEventDirectory(client)
    async for key in client.scan_iter("wr:*test-*"):
        await client.delete(key)
    for member in await client.smembers("wr:events"):
        if member.startswith("test-"):
            await client.srem("wr:events", member)
    await client.aclose()


@pytest.fixture
def event() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


async def _admit(store, event, now=NOW, *, limit=10, max_active=100, ttl=600_000, presence=60_000):
    return await store.admit(
        event, now, limit=limit, max_active=max_active, token_ttl_ms=ttl, presence_timeout_ms=presence, cycle_ms=900
    )


@pytest.mark.asyncio
async def test_la_cola_es_fifo_y_una_sola_posicion_por_usuario(backend, event):
    store, _ = backend
    for user in ("a", "b", "c"):
        await store.join(event, user, NOW)

    again = await store.join(event, "b", NOW + 5)
    third = await store.join(event, "c", NOW + 6)

    assert (again.kind, again.position, again.queue_length) == (PollKind.WAITING, 2, 3)
    assert third.position == 3 and await store.stats(event) == (3, 0)


@pytest.mark.asyncio
async def test_salir_adelanta_a_los_siguientes_y_es_idempotente(backend, event):
    store, _ = backend
    for user in ("a", "b", "c"):
        await store.join(event, user, NOW)

    await store.leave(event, "b")
    await store.leave(event, "b")
    await store.leave(event, "nunca")

    assert (await store.poll(event, "c", NOW, MIN)).position == 2
    assert (await store.poll(event, "b", NOW, MIN)).kind is PollKind.ABSENT


@pytest.mark.asyncio
async def test_poll_limita_una_consulta_por_intervalo_sin_mover_la_posicion(backend, event):
    store, _ = backend
    await store.join(event, "a", NOW)

    first = await store.poll(event, "a", NOW, MIN)
    limited = await store.poll(event, "a", NOW + 400, MIN)
    later = await store.poll(event, "a", NOW + 1500, MIN)

    assert first.kind is PollKind.WAITING and first.position == 1
    assert limited.kind is PollKind.LIMITED and 0 < limited.retry_after_ms <= MIN
    assert later.kind is PollKind.WAITING and later.position == 1


@pytest.mark.asyncio
async def test_las_colas_de_distintos_eventos_son_independientes(backend, event):
    store, _ = backend
    other = event + "-b"
    for n in range(5):
        await store.join(event, f"u{n}", NOW)
    await store.join(other, "x", NOW)

    assert (await store.poll(other, "x", NOW, MIN)).position == 1
    assert await store.stats(event) == (5, 0) and await store.stats(other) == (1, 0)


@pytest.mark.asyncio
async def test_admite_a_los_primeros_con_tasa_n_y_tope_k(backend, event):
    store, _ = backend
    for n in range(1, 31):
        await store.join(event, f"u{n:02d}", NOW)

    first = await _admit(store, event, NOW + 1000, limit=10, max_active=15)
    second = await _admit(store, event, NOW + 2000, limit=10, max_active=15)
    third = await _admit(store, event, NOW + 3000, limit=10, max_active=15)

    assert [a.user_id for a in first.admitted] == [f"u{n:02d}" for n in range(1, 11)]
    assert len(second.admitted) == 5 and len(third.admitted) == 0
    assert await store.stats(event) == (15, 15)


@pytest.mark.asyncio
async def test_quita_a_los_ausentes_sin_gastar_cupo_y_a_los_vencidos_libera_su_cupo(backend, event):
    store, _ = backend
    await store.join(event, "ausente", NOW)
    await store.join(event, "presente", NOW + 50_000)

    report = await _admit(store, event, NOW + 70_000, limit=1, max_active=1, ttl=10_000, presence=60_000)
    assert report.abandoned == 1 and [a.user_id for a in report.admitted] == ["presente"]

    await store.join(event, "siguiente", NOW + 75_000)
    later = await _admit(store, event, NOW + 80_001, limit=1, max_active=1, ttl=10_000, presence=60_000)

    assert later.expired == 1 and [a.user_id for a in later.admitted] == ["siguiente"]


@pytest.mark.asyncio
async def test_el_admitido_ve_su_estado_activo_y_un_nuevo_join_no_lo_vuelve_a_la_cola(backend, event):
    store, _ = backend
    await store.join(event, "a", NOW)
    admitted = (await _admit(store, event, NOW + 1000)).admitted[0]

    polled = await store.poll(event, "a", NOW + 2000, MIN)
    joined = await store.join(event, "a", NOW + 3000)

    assert polled.kind is joined.kind is PollKind.ADMITTED
    assert polled.expires_at_ms == joined.expires_at_ms == admitted.expires_at_ms
    assert await store.stats(event) == (0, 1)


@pytest.mark.asyncio
async def test_release_libera_el_cupo_y_borra_el_token_de_forma_idempotente(backend, event):
    store, _ = backend
    await store.join(event, "a", NOW)
    await _admit(store, event, NOW + 1000)
    await store.set_token(event, "a", "tok", 600_000)

    assert await store.release(event, "a") is True
    assert await store.release(event, "a") is False

    assert await store.get_token(event, "a") is None and await store.stats(event) == (0, 0)


@pytest.mark.asyncio
async def test_el_primer_token_guardado_es_el_que_ven_todos(backend, event):
    store, _ = backend

    first = await store.set_token(event, "a", "token-1", 60_000)
    second = await store.set_token(event, "a", "token-2", 60_000)

    assert first == second == "token-1" and await store.get_token(event, "a") == "token-1"


@pytest.mark.asyncio
async def test_dos_controladores_a_la_vez_no_sobreadmiten(backend, event):
    store, _ = backend
    for n in range(1, 201):
        await store.join(event, f"u{n:03d}", NOW)

    per_cycle = []
    for cycle in range(1, 11):
        now = NOW + cycle * 1000
        reports = await asyncio.gather(*[_admit(store, event, now, limit=7, max_active=45) for _ in range(4)])
        per_cycle.append(sum(len(r.admitted) for r in reports))

    assert all(count <= 7 for count in per_cycle)
    queued, active = await store.stats(event)
    assert active == min(45, sum(per_cycle)) and active <= 45 and queued == 200 - active


@pytest.mark.asyncio
async def test_el_directorio_proyecta_eventos_con_cola_y_descarta_mensajes_viejos(backend, event):
    _, directory = backend

    assert await directory.upsert(EventInfo(event, True, "PUBLISHED", version_ms=200)) is True
    assert await directory.upsert(EventInfo(event, False, "PUBLISHED", version_ms=100)) is False
    stored = await directory.get(event)
    assert (stored.requires_queue, stored.status, stored.version_ms) == (True, "PUBLISHED", 200)
    assert event in await directory.queue_event_ids()

    await directory.upsert(EventInfo(event, True, "CANCELLED", version_ms=300))
    assert event not in await directory.queue_event_ids() and (await directory.get(event)).cancelled
    assert await directory.get("desconocido") is None

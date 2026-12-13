"""QueueService: entrar, posición, salir, límite de consultas y orden FIFO, con dobles en memoria."""

import pytest
from waiting_room.fakes import FakeClock, FakeTokenSigner, InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.queue_service import QueueService
from waiting_room_app.domain.errors import EventNotFound, NotInQueue, QueueNotRequired, TooManyRequests
from waiting_room_app.domain.models import EventInfo, QueueStatus
from waiting_room_app.domain.policy import WaitingRoomSettings

EVENT = "evt-1"


class Env:
    def __init__(self, rng_value: float = 0.5) -> None:
        self.clock, self.store, self.directory, self.signer = FakeClock(), InMemoryQueueStore(), InMemoryEventDirectory(), FakeTokenSigner()
        self.settings = WaitingRoomSettings()
        self.service = QueueService(
            store=self.store, directory=self.directory, signer=self.signer, clock=self.clock,
            settings=self.settings, rng=lambda: rng_value,
        )

    async def publish(self, event_id: str = EVENT, *, requires_queue: bool = True, status: str = "PUBLISHED") -> None:
        await self.directory.upsert(EventInfo(event_id, requires_queue, status, version_ms=1))


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.mark.asyncio
async def test_el_primer_ingreso_queda_al_final_con_posicion_y_personas_delante(env):
    await env.publish()
    await env.service.join("a", EVENT)
    await env.service.join("b", EVENT)

    view = await env.service.join("c", EVENT)

    assert (view.status, view.position, view.ahead) == (QueueStatus.WAITING, 3, 2)
    assert view.poll_after_ms > 0 and view.admission_token is None


@pytest.mark.asyncio
async def test_un_nuevo_join_no_mueve_a_quien_ya_esta_en_la_cola(env):
    await env.publish()
    for user in ("a", "b", "c"):
        await env.service.join(user, EVENT)

    again = await env.service.join("b", EVENT)

    assert again.position == 2 and len(env.store.queue[EVENT]) == 3


@pytest.mark.asyncio
async def test_un_evento_sin_cola_responde_queue_not_required_y_no_crea_estado(env):
    await env.publish(requires_queue=False)

    with pytest.raises(QueueNotRequired):
        await env.service.join("a", EVENT)

    assert env.store.queue == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["CANCELLED"])
async def test_un_evento_cancelado_o_desconocido_responde_event_not_found(env, status):
    await env.publish("cancelado", status=status)

    for event_id in ("cancelado", "no-existe"):
        with pytest.raises(EventNotFound):
            await env.service.join("a", event_id)


@pytest.mark.asyncio
async def test_la_cola_es_fifo_entre_varios_usuarios(env):
    await env.publish()
    for user in ("a", "b", "c"):
        await env.service.join(user, EVENT)
        env.clock.advance(1)

    positions = [(await env.service.position(user, EVENT)).position for user in ("a", "b", "c")]

    assert positions == [1, 2, 3]


@pytest.mark.asyncio
async def test_la_posicion_de_quien_no_esta_en_la_cola_es_not_in_queue(env):
    await env.publish()

    with pytest.raises(NotInQueue):
        await env.service.position("nadie", EVENT)


@pytest.mark.asyncio
async def test_la_espera_sugerida_crece_con_la_posicion_hasta_un_tope_y_lleva_jitter_acotado():
    low, high = Env(rng_value=0.0), Env(rng_value=1.0)
    for env in (low, high):
        await env.publish()
        for n in range(1, 801):
            await env.store.join(EVENT, f"u{n}", env.clock.now_ms())

    near_low = (await low.service.position("u1", EVENT)).poll_after_ms
    far_low = (await low.service.position("u800", EVENT)).poll_after_ms
    near_high = (await high.service.position("u1", EVENT)).poll_after_ms
    settings = WaitingRoomSettings()

    assert near_low < far_low <= settings.poll_max_ms * (1 - settings.jitter) + 1
    assert near_low >= settings.poll_min_ms * (1 - settings.jitter) - 1
    assert near_high > near_low and near_high <= settings.poll_min_ms * (1 + settings.jitter) + 50


@pytest.mark.asyncio
async def test_consultar_dos_veces_en_menos_de_un_segundo_responde_429_y_conserva_el_lugar(env):
    await env.publish()
    await env.service.join("a", EVENT)
    await env.service.position("a", EVENT)
    env.clock.advance(0.4)

    with pytest.raises(TooManyRequests) as error:
        await env.service.position("a", EVENT)

    assert 0 < error.value.retry_after_ms <= 1000 and "a" in env.store.queue[EVENT]
    env.clock.advance(0.7)
    assert (await env.service.position("a", EVENT)).position == 1


@pytest.mark.asyncio
async def test_salir_quita_de_la_cola_y_adelanta_a_los_siguientes(env):
    await env.publish()
    for user in ("a", "b", "c"):
        await env.service.join(user, EVENT)

    await env.service.leave("b", EVENT)
    await env.service.leave("nunca-estuvo", EVENT)  # idempotente

    assert (await env.service.position("c", EVENT)).position == 2
    with pytest.raises(NotInQueue):
        await env.service.position("b", EVENT)


@pytest.mark.asyncio
async def test_quien_ya_fue_admitido_recibe_el_mismo_token_y_no_vuelve_a_la_cola(env):
    await env.publish()
    await env.service.join("a", EVENT)
    admitted = await env.store.admit(
        EVENT, env.clock.now_ms(), limit=1, max_active=10, token_ttl_ms=600_000, presence_timeout_ms=60_000, cycle_ms=900
    )
    assert [a.user_id for a in admitted.admitted] == ["a"]
    env.clock.advance(1)

    first = await env.service.position("a", EVENT)
    env.clock.advance(1)
    second = await env.service.position("a", EVENT)
    joined = await env.service.join("a", EVENT)

    assert first.status == QueueStatus.ADMITTED and first.admission_token
    assert second.admission_token == first.admission_token == joined.admission_token
    assert len(env.signer.signed) == 1 and first.expires_at_ms == admitted.admitted[0].expires_at_ms

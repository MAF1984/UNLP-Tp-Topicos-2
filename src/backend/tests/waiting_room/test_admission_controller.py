"""AdmissionController y manejadores de eventos: tasa N, tope K, presencia, tokens y liberación de cupos."""

import pytest
from waiting_room.fakes import FakeClock, FakeTokenSigner, InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.event_handlers import CatalogEventsHandler, OrderEventsHandler
from waiting_room_app.application.ports import PollKind
from waiting_room_app.domain.models import EventInfo
from waiting_room_app.domain.policy import WaitingRoomSettings

EVENT = "evt-1"


class Env:
    def __init__(self, **settings) -> None:
        self.clock, self.store, self.directory, self.signer = FakeClock(), InMemoryQueueStore(), InMemoryEventDirectory(), FakeTokenSigner()
        self.settings = WaitingRoomSettings(**settings)
        self.controller = AdmissionController(
            store=self.store, directory=self.directory, signer=self.signer, clock=self.clock, settings=self.settings
        )

    async def publish(self, event_id: str = EVENT, *, requires_queue: bool = True) -> None:
        await self.directory.upsert(EventInfo(event_id, requires_queue, "PUBLISHED", version_ms=1))

    async def enqueue(self, count: int, event_id: str = EVENT) -> None:
        for n in range(1, count + 1):
            await self.store.join(event_id, f"u{n:04d}", self.clock.now_ms())

    async def tick(self, seconds: float = 1.0) -> None:
        """Avanza el reloj, hace presentes a todos los que esperan y corre un ciclo del controlador."""
        self.clock.advance(seconds)
        for event_seen in self.store.seen.values():
            for user in event_seen:
                event_seen[user] = self.clock.now_ms()
        await self.controller.run_once()


@pytest.mark.asyncio
async def test_admite_como_maximo_n_por_ciclo_y_siempre_a_los_primeros():
    env = Env(admit_per_second=10, max_active=500)
    await env.publish()
    await env.enqueue(1000)

    for _ in range(5):
        await env.tick()

    admitted = sorted(env.store.active[EVENT])
    assert len(admitted) == 50 and admitted == [f"u{n:04d}" for n in range(1, 51)]


@pytest.mark.asyncio
async def test_no_supera_el_tope_de_compradores_activos_y_reanuda_al_liberar_un_cupo():
    env = Env(admit_per_second=10, max_active=20)
    await env.publish()
    await env.enqueue(100)

    for _ in range(5):
        await env.tick()
    assert len(env.store.active[EVENT]) == 20
    await env.store.release(EVENT, "u0001")
    await env.tick()

    assert len(env.store.active[EVENT]) == 20 and "u0021" in env.store.active[EVENT]


@pytest.mark.asyncio
async def test_solo_admite_a_quienes_siguen_presentes_y_quita_a_los_ausentes_sin_gastar_cupo():
    env = Env(admit_per_second=2, max_active=10)
    await env.publish()
    await env.enqueue(4)
    env.clock.advance(90)
    for user in ("u0003", "u0004"):  # solo los dos últimos mantienen su presencia
        env.store.seen[EVENT][user] = env.clock.now_ms()

    report = (await env.controller.run_once())[EVENT]

    assert report.abandoned == 2
    assert sorted(env.store.active[EVENT]) == ["u0003", "u0004"] and env.store.queue[EVENT] == {}


@pytest.mark.asyncio
async def test_firma_y_guarda_un_token_por_cada_admitido():
    env = Env(admit_per_second=3, max_active=10)
    await env.publish()
    await env.enqueue(3)

    await env.tick()

    assert [s[0] for s in env.signer.signed] == ["u0001", "u0002", "u0003"]
    expiry = env.clock.now_ms() + env.settings.token_ttl_s * 1000
    assert {s[2] for s in env.signer.signed} == {expiry}
    for user in ("u0001", "u0002", "u0003"):
        assert await env.store.get_token(EVENT, user)


@pytest.mark.asyncio
async def test_un_token_vencido_libera_el_cupo_para_el_siguiente():
    env = Env(admit_per_second=1, max_active=1, token_ttl_s=60)
    await env.publish()
    await env.enqueue(2)
    await env.tick()
    assert list(env.store.active[EVENT]) == ["u0001"]

    await env.tick(30)
    assert list(env.store.active[EVENT]) == ["u0001"]
    await env.tick(31)

    assert list(env.store.active[EVENT]) == ["u0002"]


@pytest.mark.asyncio
async def test_solo_recorre_los_eventos_publicados_con_cola():
    env = Env()
    await env.publish("con-cola")
    await env.publish("sin-cola", requires_queue=False)
    await env.enqueue(2, "con-cola")
    await env.enqueue(2, "sin-cola")

    report = await env.controller.run_once()

    assert set(report) == {"con-cola"} and "sin-cola" not in env.store.active


def _order(event_type: str, user_id: str = "u0001", event_id: str = EVENT) -> dict:
    return {"type": event_type, "message_id": "m-1", "payload": {"user_id": user_id, "event_id": event_id}}


@pytest.mark.asyncio
async def test_order_paid_y_order_failed_liberan_el_cupo_de_forma_idempotente():
    env = Env(admit_per_second=2, max_active=2)
    await env.publish()
    await env.enqueue(3)
    await env.tick()
    handler = OrderEventsHandler(env.store)

    assert await handler.handle(_order("ticketing.order.paid.v1")) is True
    assert await handler.handle(_order("ticketing.order.paid.v1")) is False  # entrega duplicada
    assert await handler.handle(_order("ticketing.order.failed.v1", user_id="u0002")) is True
    await env.tick()

    assert sorted(env.store.active[EVENT]) == ["u0003"]
    assert await env.store.get_token(EVENT, "u0001") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("envelope", [{"type": "ticketing.order.refunded.v1", "payload": {}}, {"type": "ticketing.order.paid.v1", "payload": {}}, {}])
async def test_ignora_los_eventos_que_no_conoce_o_incompletos(envelope):
    env = Env()

    assert await OrderEventsHandler(env.store).handle(envelope) is False


def _catalog(event_type: str, *, version: str, **payload) -> dict:
    return {"type": event_type, "occurred_at": version, "payload": {"event_id": EVENT, "status": "PUBLISHED", **payload}}


@pytest.mark.asyncio
async def test_proyecta_requires_queue_y_el_estado_de_los_eventos_de_catalog():
    env = Env()
    handler = CatalogEventsHandler(env.directory)

    await handler.handle(_catalog("catalog.event.published.v1", version="2027-01-01T10:00:00+00:00", requires_queue=True))
    assert (await env.directory.get(EVENT)).requires_queue is True

    await handler.handle(_catalog("catalog.event.updated.v1", version="2027-01-01T11:00:00+00:00", requires_queue=False))
    assert (await env.directory.get(EVENT)).requires_queue is False

    await handler.handle(_catalog("catalog.event.cancelled.v1", version="2027-01-01T12:00:00+00:00", status="CANCELLED"))
    assert (await env.directory.get(EVENT)).cancelled is True


@pytest.mark.asyncio
async def test_un_mensaje_viejo_no_revierte_a_uno_nuevo_y_sin_el_campo_se_asume_false():
    env = Env()
    handler = CatalogEventsHandler(env.directory)
    await handler.handle(_catalog("catalog.event.updated.v1", version="2027-01-01T11:00:00+00:00", requires_queue=True))

    applied = await handler.handle(_catalog("catalog.event.published.v1", version="2027-01-01T09:00:00+00:00", requires_queue=False))

    assert applied is False and (await env.directory.get(EVENT)).requires_queue is True
    await handler.handle(_catalog("catalog.event.updated.v1", version="2027-01-01T12:00:00+00:00"))  # sin requires_queue
    assert (await env.directory.get(EVENT)).requires_queue is False


@pytest.mark.asyncio
async def test_quien_fue_admitido_ve_su_estado_activo_al_consultar():
    env = Env(admit_per_second=1, max_active=1)
    await env.publish()
    await env.enqueue(1)
    await env.tick()

    result = await env.store.poll(EVENT, "u0001", env.clock.now_ms(), 1000)

    assert result.kind is PollKind.ADMITTED

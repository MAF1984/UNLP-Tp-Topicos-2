"""Bucle de admisión, workers de RabbitMQ, verificador de Identity y cableado de `create_app` por defecto."""

import asyncio
import dataclasses
import json
import os
import uuid

import aio_pika
import pytest
from httpx import ASGITransport, AsyncClient
from shared.jwt_factory import TestJWTFactory
from waiting_room.fakes import FakeClock, FakeTokenSigner, InMemoryEventDirectory, InMemoryQueueStore

from waiting_room_app.application.admission_controller import AdmissionController
from waiting_room_app.application.event_handlers import CatalogEventsHandler, OrderEventsHandler
from waiting_room_app.domain.errors import AuthUnavailable, Unauthenticated
from waiting_room_app.domain.models import EventInfo
from waiting_room_app.domain.policy import WaitingRoomSettings
from waiting_room_app.infrastructure.background import AdmissionLoop
from waiting_room_app.infrastructure.clock import SystemClock
from waiting_room_app.infrastructure.config import amqp_url, redis_url, settings_from_env
from waiting_room_app.infrastructure.messaging.rabbitmq_topology import (
    CATALOG_EVENTS_SPEC,
    TICKETING_EVENTS_SPEC,
    dlq_name,
    wait_queue_name,
)
from waiting_room_app.infrastructure.messaging.workers import MessagingWorkers
from waiting_room_app.infrastructure.metrics import Metrics
from waiting_room_app.infrastructure.security.identity_verifier import IdentityJWKSVerifier
from waiting_room_app.main import create_app

EVENT = "evt-1"


def _loop(**settings):
    clock, store, directory = FakeClock(), InMemoryQueueStore(), InMemoryEventDirectory()
    controller = AdmissionController(
        store=store, directory=directory, signer=FakeTokenSigner(), clock=clock, settings=WaitingRoomSettings(**settings)
    )
    metrics = Metrics()
    return AdmissionLoop(controller, store, directory, metrics, interval_s=0.01), store, directory, clock, metrics


@pytest.mark.asyncio
async def test_un_ciclo_admite_y_actualiza_las_metricas_por_evento():
    loop, store, directory, clock, metrics = _loop(admit_per_second=2, max_active=5)
    await directory.upsert(EventInfo(EVENT, True, "PUBLISHED", 1))
    for user in ("a", "b", "c"):
        await store.join(EVENT, user, clock.now_ms())
    clock.advance(1)
    for user in store.seen[EVENT]:
        store.seen[EVENT][user] = clock.now_ms()

    await loop.tick()

    text = metrics.render().decode()
    assert f'waiting_room_admitted_total{{event="{EVENT}"}} 2.0' in text
    assert f'waiting_room_queue_length{{event="{EVENT}"}} 1.0' in text
    assert f'waiting_room_active{{event="{EVENT}"}} 2.0' in text


@pytest.mark.asyncio
async def test_un_ciclo_sobrevive_a_redis_caido_y_a_un_error_inesperado(caplog):
    loop, store, directory, _, _ = _loop()
    await directory.upsert(EventInfo(EVENT, True, "PUBLISHED", 1))
    store.fail = True

    await loop.tick()  # QueueUnavailable: se registra y no se propaga
    store.fail = False
    loop._controller.run_once = _boom  # un error inesperado tampoco detiene al controlador
    await loop.tick()

    assert "admission cycle skipped" in caplog.text and "admission cycle failed" in caplog.text


async def _boom():
    raise RuntimeError("inesperado")


@pytest.mark.asyncio
async def test_la_tarea_de_fondo_corre_ciclos_hasta_que_se_la_detiene():
    loop, store, directory, clock, _ = _loop(admit_per_second=1, max_active=1)
    await directory.upsert(EventInfo(EVENT, True, "PUBLISHED", 1))
    await store.join(EVENT, "a", clock.now_ms())

    loop.start()
    await asyncio.sleep(0.1)
    await loop.stop()

    assert "a" in store.active[EVENT]
    await loop.stop()  # detener dos veces no falla


def test_el_reloj_del_sistema_devuelve_milisegundos_actuales():
    import time

    assert abs(SystemClock().now_ms() - int(time.time() * 1000)) < 1000


def test_configuracion_desde_el_entorno_y_valores_por_defecto():
    assert settings_from_env({}) == WaitingRoomSettings()
    custom = settings_from_env({"WR_ADMIT_PER_SECOND": "25", "WR_MAX_ACTIVE": "7", "WR_POLL_JITTER": "0.1"})
    assert (custom.admit_per_second, custom.max_active, custom.jitter) == (25, 7, 0.1)
    assert redis_url({}) == "redis://redis-queue:6379/0" and redis_url({"WR_REDIS_URL": "redis://x:1/2"}) == "redis://x:1/2"
    assert amqp_url({"RABBITMQ_HOST": "h", "RABBITMQ_PORT": "1", "RABBITMQ_USER": "u", "RABBITMQ_PASSWORD": "p"}) == "amqp://u:p@h:1/"
    assert amqp_url({"RABBITMQ_URL": "amqp://z/"}) == "amqp://z/"


# ------------------------------------------------------------------------------------------ verificador de Identity
def _verifier(factory: TestJWTFactory, **kwargs) -> IdentityJWKSVerifier:
    async def fetch() -> dict:
        return factory.jwks()

    return IdentityJWKSVerifier(jwks_fetcher=fetch, issuer=factory.issuer, audience=factory.audience, **kwargs)


@pytest.mark.asyncio
async def test_el_verificador_acepta_un_jwt_valido_y_devuelve_el_principal():
    factory = TestJWTFactory()

    principal = await _verifier(factory).verify(factory.mint(sub="u-1", role="client"))

    assert (principal.user_id, principal.role, principal.is_client) == ("u-1", "client", True)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["kid_desconocido", "vencido", "otra_audiencia", "hs256", "malformado"])
async def test_el_verificador_rechaza_los_tokens_invalidos(case):
    factory = TestJWTFactory()
    tokens = {
        "kid_desconocido": factory.mint(kid="no-existe"),
        "vencido": factory.mint(exp_offset=-300),
        "otra_audiencia": factory.mint(aud="otra"),
        "hs256": factory.mint(alg="HS256"),
        "malformado": "esto-no-es-un-jwt",
    }

    with pytest.raises(Unauthenticated):
        await _verifier(factory, unknown_cooldown=0).verify(tokens[case])


@pytest.mark.asyncio
async def test_si_identity_cae_con_claves_en_cache_se_sigue_y_sin_cache_es_auth_unavailable():
    factory = TestJWTFactory()
    state = {"fail": False}

    async def fetch() -> dict:
        if state["fail"]:
            raise OSError("identity caído")
        return factory.jwks()

    cached = IdentityJWKSVerifier(jwks_fetcher=fetch, issuer=factory.issuer, audience=factory.audience, cache_ttl=0)
    await cached.verify(factory.mint())
    state["fail"] = True
    await cached.verify(factory.mint())  # stale-if-error

    cold = IdentityJWKSVerifier(jwks_fetcher=fetch, issuer=factory.issuer, audience=factory.audience)
    with pytest.raises(AuthUnavailable):
        await cold.verify(factory.mint())


# ------------------------------------------------------------------------------------------ cableado por defecto
@pytest.mark.asyncio
async def test_create_app_por_defecto_cablea_redis_y_el_bucle_de_admision(monkeypatch):
    url = os.getenv("WR_REDIS_URL")
    if not url:
        pytest.skip("Requiere redis-queue (WR_REDIS_URL)")
    monkeypatch.setenv("WR_REDIS_URL", url)
    monkeypatch.setenv("WR_ALLOW_EPHEMERAL_KEY", "true")
    monkeypatch.setenv("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:1/")  # sin broker: los workers reintentan en silencio
    app = create_app()

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://wr") as client:
            health = await client.get("/health")
            jwks = await client.get("/.well-known/jwks.json")
            metrics = await client.get("/metrics")

    assert health.json() == {"status": "ok", "service": "waiting-room", "checks": {"redis_queue": "ok"}}
    assert jwks.status_code == 200 and "waiting_room_requests_total" in metrics.text


@pytest.mark.asyncio
async def test_el_modulo_expone_app_al_pedirla_y_falla_sin_clave(monkeypatch):
    import waiting_room_app.main as main_module

    monkeypatch.setenv("WR_ALLOW_EPHEMERAL_KEY", "true")
    assert main_module.app.title == "Waiting Room Service"
    monkeypatch.delenv("WR_ALLOW_EPHEMERAL_KEY")
    monkeypatch.delenv("WR_SIGNING_KEY_PEM", raising=False)
    with pytest.raises(RuntimeError, match="WR_SIGNING_KEY_PEM"):
        main_module.create_app()
    with pytest.raises(AttributeError):
        main_module.no_existe  # noqa: B018


# ------------------------------------------------------------------------------------------ workers de RabbitMQ
def _amqp() -> str:
    host = os.getenv("RABBITMQ_HOST")
    if not host:
        pytest.skip("Requiere RabbitMQ (RABBITMQ_HOST)")
    return f"amqp://{os.getenv('RABBITMQ_USER', 'guest')}:{os.getenv('RABBITMQ_PASSWORD', 'guest')}@{host}:{os.getenv('RABBITMQ_PORT', '5672')}/"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_los_workers_se_conectan_consumen_y_se_detienen():
    prefix = f"test.{uuid.uuid4().hex[:8]}"
    catalog_spec = dataclasses.replace(CATALOG_EVENTS_SPEC, queue=f"{prefix}.catalog")
    order_spec = dataclasses.replace(TICKETING_EVENTS_SPEC, queue=f"{prefix}.orders")
    store, directory = InMemoryQueueStore(), InMemoryEventDirectory()
    workers = MessagingWorkers(
        _amqp(), CatalogEventsHandler(directory), OrderEventsHandler(store), retry_s=0.05,
        exchange=f"{prefix}.events", catalog_spec=catalog_spec, order_spec=order_spec,
    )
    connection = await aio_pika.connect_robust(_amqp())
    channel = await connection.channel()
    try:
        workers.start()
        exchange = None
        for _ in range(100):  # espera a que los workers declaren la topología
            try:
                exchange = await channel.declare_exchange(
                    f"{prefix}.events", aio_pika.ExchangeType.TOPIC, durable=True, passive=True
                )
                break
            except Exception:  # noqa: BLE001 - todavía no existe: el canal se cierra y se abre otro
                channel = await connection.channel()
                await asyncio.sleep(0.05)
        event_id = str(uuid.uuid4())
        message = {"message_id": "m-1", "type": "catalog.event.published.v1", "occurred_at": "2027-01-01T10:00:00+00:00",
                   "payload": {"event_id": event_id, "status": "PUBLISHED", "requires_queue": True}}
        await exchange.publish(aio_pika.Message(body=json.dumps(message).encode()), routing_key=message["type"])
        for _ in range(100):
            if await directory.get(event_id):
                break
            await asyncio.sleep(0.05)
        assert (await directory.get(event_id)).requires_queue is True
    finally:
        await workers.stop()
        for queue in (catalog_spec.queue, order_spec.queue):
            for name in (queue, dlq_name(queue), *(wait_queue_name(queue, n) for n in range(1, 5))):
                await channel.queue_delete(name)
        await channel.exchange_delete(f"{prefix}.events")
        await connection.close()


@pytest.mark.asyncio
async def test_los_workers_reintentan_mientras_el_broker_no_responde_y_se_pueden_detener(caplog):
    workers = MessagingWorkers(
        "amqp://guest:guest@127.0.0.1:1/", CatalogEventsHandler(InMemoryEventDirectory()),
        OrderEventsHandler(InMemoryQueueStore()), retry_s=0.05,
    )

    with caplog.at_level("WARNING", logger="waiting_room.messaging"):
        workers.start()
        await asyncio.sleep(0.3)
        await workers.stop()

    assert "RabbitMQ no disponible" in caplog.text

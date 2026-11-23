"""Tarea 7.6 (parte de aplicación): consumo idempotente con inbox y política de reintento."""

import random
import uuid

import pytest

from tests.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def envelope(message_id=None):
    return {"message_id": message_id or str(uuid.uuid4()), "type": "payments.payment.succeeded.v1", "version": 1,
            "occurred_at": "2026-11-23T12:00:00+00:00", "trace_id": "t", "aggregate_id": "o1", "payload": {}}


@pytest.mark.asyncio
async def test_un_mensaje_entregado_3_veces_produce_un_solo_efecto():
    """
    GIVEN un handler que cuenta efectos
    WHEN el broker entrega 3 veces el mismo message_id al mismo consumidor
    THEN el efecto ocurre una vez y las otras dos entregas se reportan como duplicadas
    """
    from app.application.event_consumer import process_event

    db, effects = InMemoryDb(), []

    async def handler(uow, message):
        effects.append(message["message_id"])

    message = envelope()
    results = [await process_event(lambda: FakeUnitOfWork(db), message, "ticketing", handler) for _ in range(3)]

    assert results == [True, False, False] and len(effects) == 1


@pytest.mark.asyncio
async def test_si_el_handler_falla_la_entrega_no_queda_marcada_como_vista():
    """
    GIVEN un handler que falla la primera vez
    WHEN el mensaje se entrega, falla, y se reentrega
    THEN el rollback deshace el inbox y la reentrega procesa el efecto
    """
    from app.application.event_consumer import process_event

    db, calls = InMemoryDb(), []

    async def flaky(uow, message):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("falla transitoria")

    message = envelope()
    with pytest.raises(RuntimeError):
        await process_event(lambda: FakeUnitOfWork(db), message, "ticketing", flaky)
    assert await process_event(lambda: FakeUnitOfWork(db), message, "ticketing", flaky) is True
    assert len(calls) == 2


def test_backoff_exponencial_con_jitter_y_tope_de_5_intentos():
    """
    GIVEN la política de reintento (base 1 s, factor 2, jitter ±25 %, máximo 5 intentos)
    WHEN se calcula la espera tras cada falla
    THEN crece 1, 2, 4, 8 s dentro del jitter y tras el 5.º intento el mensaje va a la DLQ
    """
    from app.application.event_consumer import MAX_ATTEMPTS, RetryPolicy

    policy = RetryPolicy(base_delay_s=1.0, jitter=0.25)
    assert MAX_ATTEMPTS == 5
    rng = random.Random(7)
    for attempt, nominal in [(1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0)]:
        delay = policy.delay_s(attempt, rng)
        assert nominal * 0.75 <= delay <= nominal * 1.25
    assert policy.delay_s(2, random.Random(1)) != policy.delay_s(2, random.Random(2))  # el jitter varía
    assert policy.should_dead_letter(4) is False and policy.should_dead_letter(5) is True

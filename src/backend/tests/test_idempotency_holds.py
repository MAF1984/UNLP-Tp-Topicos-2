"""Tarea 2.6: Idempotency-Key sobre POST /holds (spec ticketing-orders-idempotency, D6, ADR 002)."""

import uuid
from datetime import timedelta

import pytest

from tests.support_ticketing import (
    USER_A,
    USER_B,
    active_allocations,
    assert_error,
    hold_payload,
    insert_in_progress_key,
    make_event,
    only_ticketing,
    post_hold,
    seed_event,
)

pytestmark = only_ticketing

RANDOM_PAYLOAD = {"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}


@pytest.mark.asyncio
async def test_sin_header_responde_422_key_required(client):
    """
    GIVEN una solicitud de hold sin Idempotency-Key
    WHEN se envía POST /holds
    THEN responde 422 IDEMPOTENCY_KEY_REQUIRED
    """
    resp = await client.post("/holds", json=RANDOM_PAYLOAD)
    assert_error(resp, 422, "IDEMPOTENCY_KEY_REQUIRED")


@pytest.mark.asyncio
async def test_header_que_no_es_uuid_responde_422_key_required(client):
    """
    GIVEN una Idempotency-Key que no es un UUID válido
    WHEN se envía POST /holds
    THEN responde 422 IDEMPOTENCY_KEY_REQUIRED
    """
    resp = await client.post("/holds", json=RANDOM_PAYLOAD, headers={"Idempotency-Key": "no-es-uuid"})
    assert_error(resp, 422, "IDEMPOTENCY_KEY_REQUIRED")


@pytest.mark.asyncio
async def test_misma_clave_y_payload_devuelve_la_respuesta_almacenada(client, engine):
    """
    GIVEN un hold creado con la clave K
    WHEN se repite la misma solicitud con K
    THEN devuelve la misma respuesta (mismo hold_id) y no crea otra asignación
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    payload, key = hold_payload(event, seats=("A1",)), str(uuid.uuid4())

    first = await post_hold(client, payload, key)
    second = await post_hold(client, payload, key)

    assert first.status_code == 201, first.text
    assert second.status_code == first.status_code
    assert second.json() == first.json()
    assert await active_allocations(engine, event.seats["A1"]) == 1


@pytest.mark.asyncio
async def test_misma_clave_con_otro_payload_responde_422_reused(client, engine):
    """
    GIVEN la clave K usada con el asiento A1
    WHEN se envía K con otro payload (asiento A2)
    THEN responde 422 IDEMPOTENCY_KEY_REUSED y A2 no se retiene
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    key = str(uuid.uuid4())
    first = await post_hold(client, hold_payload(event, seats=("A1",)), key)
    assert first.status_code == 201, first.text

    resp = await post_hold(client, hold_payload(event, seats=("A2",)), key)

    assert_error(resp, 422, "IDEMPOTENCY_KEY_REUSED")
    assert await active_allocations(engine, event.seats["A2"]) == 0


@pytest.mark.asyncio
async def test_solicitud_en_curso_responde_409_con_retry_after(client, engine, clock):
    """
    GIVEN la clave K en estado IN_PROGRESS con locked_until vigente
    WHEN llega la misma solicitud con K
    THEN responde 409 IDEMPOTENCY_IN_PROGRESS con header Retry-After (segundos, mínimo 1)
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    payload, key = hold_payload(event, seats=("A1",)), str(uuid.uuid4())
    await insert_in_progress_key(
        engine, user_id=USER_A, key=key, route="/holds", body=payload, locked_until=clock.now() + timedelta(seconds=30)
    )

    resp = await post_hold(client, payload, key)

    assert_error(resp, 409, "IDEMPOTENCY_IN_PROGRESS")
    assert int(resp.headers["Retry-After"]) >= 1
    assert await active_allocations(engine, event.seats["A1"]) == 0


@pytest.mark.asyncio
async def test_la_clave_de_otro_usuario_es_independiente(client, engine):
    """
    GIVEN la clave K usada por el usuario A (cuyo replay devuelve su respuesta almacenada)
    WHEN el usuario B envía la misma clave con otro asiento
    THEN se procesa como una solicitud nueva (201, hold distinto), sin 422 REUSED ni replay
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    key = str(uuid.uuid4())
    first = await post_hold(client, hold_payload(event, seats=("A1",)), key)
    assert first.status_code == 201, first.text
    own_replay = await post_hold(client, hold_payload(event, seats=("A1",)), key)
    assert (own_replay.status_code, own_replay.json()) == (201, first.json()), (
        "el replay del propio usuario debe devolver la respuesta almacenada"
    )

    client.app.state.identity.set(USER_B)
    second = await post_hold(client, hold_payload(event, seats=("A2",)), key)

    assert second.status_code == 201, second.text
    assert second.json()["hold_id"] != first.json()["hold_id"]


@pytest.mark.asyncio
async def test_clave_vencida_a_las_24_horas_se_procesa_como_nueva(client, engine, clock):
    """
    GIVEN la clave K usada hace más de 24 h (FakeClock), que antes de vencer hacía replay
    WHEN se repite la misma solicitud con K
    THEN se procesa como nueva (201 con otro hold_id), no como replay
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    payload, key = hold_payload(event, seats=("A1",)), str(uuid.uuid4())
    first = await post_hold(client, payload, key)
    assert first.status_code == 201, first.text
    replay = await post_hold(client, payload, key)
    assert (replay.status_code, replay.json()) == (201, first.json()), "dentro de las 24 h la clave hace replay"

    clock.advance(hours=24, seconds=1)
    second = await post_hold(client, payload, key)

    assert second.status_code == 201, second.text
    assert second.json()["hold_id"] != first.json()["hold_id"]

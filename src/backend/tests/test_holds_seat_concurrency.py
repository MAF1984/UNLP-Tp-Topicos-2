"""Tareas 2.2 a 2.4: holds de asientos numerados sin doble venta (spec ticketing-holds, ADR 002)."""

import asyncio
from collections import Counter
from datetime import timedelta

import pytest

from tests.inventory_invariants import assert_inventory_invariants
from tests.support_ticketing import (
    active_allocations,
    assert_error,
    hold_payload,
    insert_allocation,
    make_event,
    only_ticketing,
    post_hold,
    scalar,
    seed_event,
)

pytestmark = only_ticketing


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_100_tareas_sobre_el_mismo_asiento_un_solo_exito(client, engine):
    """
    GIVEN un asiento numérico disponible
    WHEN 100 clientes piden retener el mismo asiento a la vez
    THEN exactamente 1 recibe 201 y 99 reciben 409 SEAT_UNAVAILABLE, con 1 sola asignación activa
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    payload = hold_payload(event, seats=("A1",))

    responses = await asyncio.gather(*[post_hold(client, payload) for _ in range(100)])

    assert Counter(r.status_code for r in responses) == {201: 1, 409: 99}
    for r in responses:
        if r.status_code == 409:
            assert_error(r, 409, "SEAT_UNAVAILABLE")
    assert await active_allocations(engine, event.seats["A1"]) == 1
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_asiento_vendido_responde_409(client, engine, clock):
    """
    GIVEN un asiento en estado SOLD
    WHEN otro cliente pide retenerlo
    THEN responde 409 SEAT_UNAVAILABLE y no se crea otra asignación
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    await insert_allocation(
        engine, event_id=event.event_id, seat_id=event.seats["A1"], status="SOLD",
        held_until=clock.now() + timedelta(days=365),
    )

    resp = await post_hold(client, hold_payload(event, seats=("A1",)))

    assert_error(resp, 409, "SEAT_UNAVAILABLE")
    assert await active_allocations(engine, event.seats["A1"]) == 1


@pytest.mark.asyncio
async def test_hold_vencido_no_tomado_por_el_job_se_cede(client, engine, clock):
    """
    GIVEN un hold HELD con held_until vencido que el job de expiración todavía no procesó
    WHEN otro cliente pide el mismo asiento
    THEN recibe 201 y el hold anterior queda EXPIRED (la corrección no depende del job)
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    old_hold = await insert_allocation(
        engine, event_id=event.event_id, seat_id=event.seats["A1"], status="HELD",
        held_until=clock.now() - timedelta(minutes=1),
    )

    resp = await post_hold(client, hold_payload(event, seats=("A1",)))

    assert resp.status_code == 201, resp.text
    assert resp.json()["hold_id"] != old_hold
    assert await scalar(engine, "SELECT status FROM seat_allocation WHERE hold_id = :h", h=old_hold) == "EXPIRED"
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=old_hold) == "EXPIRED"
    assert await active_allocations(engine, event.seats["A1"]) == 1
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_multi_asiento_con_uno_ocupado_no_retiene_ninguno(client, engine, clock):
    """
    GIVEN A2 ocupado (SOLD) y A1 libre
    WHEN se pide el hold [A1, A2]
    THEN responde 409 SEAT_UNAVAILABLE y A1 no queda retenido (todo o nada)
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    await insert_allocation(
        engine, event_id=event.event_id, seat_id=event.seats["A2"], status="SOLD",
        held_until=clock.now() + timedelta(days=365),
    )

    resp = await post_hold(client, hold_payload(event, seats=("A1", "A2")))

    assert_error(resp, 409, "SEAT_UNAVAILABLE")
    assert await active_allocations(engine, event.seats["A1"]) == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_holds_cruzados_en_paralelo_no_producen_deadlock(client, engine):
    """
    GIVEN 10 pares de asientos libres
    WHEN por cada par se piden en paralelo [X, Y] y [Y, X]
    THEN en cada ronda uno recibe 201 y el otro 409, dentro de un plazo (sin deadlock) y con invariantes
    """
    labels = tuple(f"{row}{i}" for i in range(1, 11) for row in "AB")
    event = await seed_event(engine, make_event(seats=labels))

    for i in range(1, 11):
        a, b = f"A{i}", f"B{i}"
        first = post_hold(client, hold_payload(event, seats=(a, b)))
        second = post_hold(client, hold_payload(event, seats=(b, a)))
        responses = await asyncio.wait_for(asyncio.gather(first, second), timeout=15)

        assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
        assert_error(next(r for r in responses if r.status_code == 409), 409, "SEAT_UNAVAILABLE")
        assert await active_allocations(engine, event.seats[a]) == 1
        assert await active_allocations(engine, event.seats[b]) == 1
    await assert_inventory_invariants(engine)

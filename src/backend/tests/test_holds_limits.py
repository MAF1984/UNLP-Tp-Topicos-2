"""Tarea 2.11: límites por orden (6 asientos, 8 entradas) y asiento inexistente (spec ticketing-holds)."""

import uuid

import pytest

from tests.inventory_invariants import assert_inventory_invariants
from tests.support_ticketing import (
    active_allocations,
    assert_error,
    hold_payload,
    make_event,
    only_ticketing,
    post_hold,
    seed_event,
    zone_available,
)

pytestmark = only_ticketing


@pytest.mark.asyncio
async def test_siete_asientos_superan_el_limite(client, engine):
    """
    GIVEN 7 asientos libres
    WHEN se pide un hold con los 7
    THEN responde 422 LIMIT_EXCEEDED y ningún asiento queda retenido
    """
    labels = tuple(f"A{i}" for i in range(1, 8))
    event = await seed_event(engine, make_event(seats=labels))

    resp = await post_hold(client, hold_payload(event, seats=labels))

    assert_error(resp, 422, "LIMIT_EXCEEDED")
    for label in labels:
        assert await active_allocations(engine, event.seats[label]) == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_nueve_entradas_de_zona_superan_el_limite(client, engine):
    """
    GIVEN una zona con 100 entradas
    WHEN se piden 9 entradas
    THEN responde 422 LIMIT_EXCEEDED y available sigue en 100
    """
    event = await seed_event(engine, make_event(zones={"GA": 100}))

    resp = await post_hold(client, hold_payload(event, zones={"GA": 9}))

    assert_error(resp, 422, "LIMIT_EXCEEDED")
    assert await zone_available(engine, event.zones["GA"]) == 100
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_asiento_inexistente_responde_404(client):
    """
    GIVEN un asiento que no existe en el evento
    WHEN se pide un hold con ese seat_id
    THEN responde 404 SEAT_NOT_FOUND
    """
    payload = {"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}
    resp = await post_hold(client, payload)
    assert_error(resp, 404, "SEAT_NOT_FOUND")

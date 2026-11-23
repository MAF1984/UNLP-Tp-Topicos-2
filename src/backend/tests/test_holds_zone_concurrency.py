"""Tarea 2.5: cupos de zona sin sobreventa (spec ticketing-holds, ADR 002 y 011)."""

import asyncio
from collections import Counter

import pytest

from tests.inventory_invariants import assert_inventory_invariants
from tests.support_ticketing import (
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
@pytest.mark.adr_criteria
async def test_200_solicitudes_sobre_zona_de_50_vende_exactamente_50(client, engine):
    """
    GIVEN una zona general de capacidad 50
    WHEN 200 clientes piden 1 entrada a la vez
    THEN 50 reciben 201 y 150 reciben 409 ZONE_SOLD_OUT, con available = 0 e invariantes
    """
    event = await seed_event(engine, make_event(zones={"GA": 50}))
    payload = hold_payload(event, zones={"GA": 1})

    responses = await asyncio.gather(*[post_hold(client, payload) for _ in range(200)])

    assert Counter(r.status_code for r in responses) == {201: 50, 409: 150}
    for r in responses:
        if r.status_code == 409:
            assert_error(r, 409, "ZONE_SOLD_OUT")
    assert await zone_available(engine, event.zones["GA"]) == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_pedir_mas_de_lo_disponible_no_cambia_el_inventario(client, engine):
    """
    GIVEN una zona con 1 entrada disponible
    WHEN se piden 2 entradas
    THEN responde 409 ZONE_SOLD_OUT y available sigue en 1
    """
    event = await seed_event(engine, make_event(zones={"GA": 1}))

    resp = await post_hold(client, hold_payload(event, zones={"GA": 2}))

    assert_error(resp, 409, "ZONE_SOLD_OUT")
    assert await zone_available(engine, event.zones["GA"]) == 1
    await assert_inventory_invariants(engine)

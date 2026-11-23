"""Tarea 2.9: lock optimista por `version` sobre hold (spec ticketing-holds, D5)."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from tests.inventory_invariants import assert_inventory_invariants
from tests.support_ticketing import (
    assert_error,
    hold_payload,
    make_event,
    only_ticketing,
    post_hold,
    scalar,
    seed_event,
    zone_available,
)

pytestmark = only_ticketing


@pytest.mark.asyncio
async def test_liberar_con_if_match_desactualizado_responde_409_stale_version(client, engine):
    """
    GIVEN un hold cuya version avanzó a 2 (otro proceso lo modificó)
    WHEN el cliente envía DELETE /holds/{id} con If-Match: 1
    THEN responde 409 STALE_VERSION y el hold sigue HELD; con If-Match: 2 se libera (200 RELEASED)
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    created = await post_hold(client, hold_payload(event, seats=("A1",)))
    assert created.status_code == 201, created.text
    hold_id = created.json()["hold_id"]
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE hold SET version = version + 1 WHERE hold_id = :h"), {"h": hold_id})

    stale = await client.delete(f"/holds/{hold_id}", headers={"If-Match": "1"})

    assert_error(stale, 409, "STALE_VERSION")
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold_id) == "HELD"
    fresh = await client.delete(f"/holds/{hold_id}", headers={"If-Match": "2"})
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["status"] == "RELEASED"


@pytest.mark.asyncio
async def test_liberar_hold_inexistente_responde_404(client):
    """
    GIVEN un hold que no existe
    WHEN se envía DELETE /holds/{id}
    THEN responde 404 HOLD_NOT_FOUND
    """
    resp = await client.delete(f"/holds/{uuid.uuid4()}", headers={"If-Match": "1"})
    assert_error(resp, 404, "HOLD_NOT_FOUND")


@pytest.mark.asyncio
async def test_liberacion_y_expiracion_simultaneas_aplican_una_sola(client, engine):
    """
    GIVEN un hold de zona (3 entradas, capacity 10) con held_until vencido y version 1
    WHEN en paralelo el cliente lo libera (If-Match: 1) y corre el ciclo de expiración
    THEN se aplica una sola transición: version = 2 y el cupo se restituye exactamente una vez (available = 10)
    """
    event = await seed_event(engine, make_event(zones={"GA": 10}))
    created = await post_hold(client, hold_payload(event, zones={"GA": 3}))
    assert created.status_code == 201, created.text
    hold_id = created.json()["hold_id"]
    assert await zone_available(engine, event.zones["GA"]) == 7
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE hold SET held_until = held_until - interval '1 hour' WHERE hold_id = :h"), {"h": hold_id})
        await conn.execute(text("UPDATE zone_hold SET held_until = held_until - interval '1 hour' WHERE hold_id = :h"), {"h": hold_id})

    from app.application.expiration_service import ExpirationService

    service: ExpirationService = client.app.state.expiration_service
    release, expire = await asyncio.gather(
        client.delete(f"/holds/{hold_id}", headers={"If-Match": "1"}), service.run_once()
    )

    assert release.status_code in (200, 409), release.text
    if release.status_code == 409:
        assert release.json()["code"] in ("STALE_VERSION", "HOLD_EXPIRED")
    assert await scalar(engine, "SELECT version FROM hold WHERE hold_id = :h", h=hold_id) == 2
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold_id) in ("RELEASED", "EXPIRED")
    assert await zone_available(engine, event.zones["GA"]) == 10
    await assert_inventory_invariants(engine)

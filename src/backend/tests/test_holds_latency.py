"""Tarea 5.7: prueba de humo de latencia de POST /holds (meta ADR 012: p95 < 400 ms, sin concurrencia extrema)."""

import time

import pytest

from tests.support_ticketing import hold_payload, make_event, only_ticketing, post_hold, seed_event

pytestmark = only_ticketing

SAMPLES = 60
P95_BUDGET_MS = 400


@pytest.mark.asyncio
async def test_p95_de_crear_hold_cumple_la_meta(client, engine):
    """
    GIVEN 60 asientos libres
    WHEN se crean 60 holds secuenciales de un asiento cada uno
    THEN todos responden 201 y el p95 de latencia es menor a 400 ms (se informa la medición)
    """
    labels = tuple(f"A{i}" for i in range(1, SAMPLES + 1))
    event = await seed_event(engine, make_event(seats=labels))
    durations = []
    for label in labels:
        started = time.perf_counter()
        resp = await post_hold(client, hold_payload(event, seats=(label,)))
        durations.append((time.perf_counter() - started) * 1000)
        assert resp.status_code == 201, resp.text

    durations.sort()
    p95 = durations[int(len(durations) * 0.95) - 1]
    print(f"\nPOST /holds: n={len(durations)} p50={durations[len(durations) // 2]:.1f} ms p95={p95:.1f} ms max={durations[-1]:.1f} ms")
    assert p95 < P95_BUDGET_MS

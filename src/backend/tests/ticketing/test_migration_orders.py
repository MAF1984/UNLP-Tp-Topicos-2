"""Tarea 10.1: migración de orders, ticket y refund de Ticketing (D4)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.ticketing.support_ticketing import USER_A

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
EXPECTED = {
    "orders": {
        "order_id": ("uuid", "NO"), "hold_id": ("uuid", "NO"), "user_id": ("uuid", "NO"), "status": ("text", "NO"),
        "total_minor": ("bigint", "NO"), "currency": ("character", "NO"), "payment_id": ("text", "YES"),
        "payment_attempts": ("integer", "NO"), "next_payment_attempt_at": ("timestamp with time zone", "YES"),
        "failure_reason": ("text", "YES"), "failure_detail": ("text", "YES"), "version": ("integer", "NO"),
        "created_at": ("timestamp with time zone", "NO"),
    },
    "ticket": {
        "ticket_id": ("uuid", "NO"), "order_id": ("uuid", "NO"), "seat_id": ("uuid", "YES"), "zone_id": ("uuid", "YES"),
        "status": ("text", "NO"),
    },
    "refund": {
        "refund_id": ("uuid", "NO"), "order_id": ("uuid", "NO"), "payment_id": ("text", "NO"), "status": ("text", "NO"),
        "reason": ("text", "YES"), "created_at": ("timestamp with time zone", "NO"),
        "user_id": ("uuid", "YES"), "event_id": ("uuid", "YES"), "kind": ("text", "NO"),
        "version": ("integer", "NO"), "decided_by": ("uuid", "YES"),
        "decided_at": ("timestamp with time zone", "YES"), "decision_note": ("text", "YES"),
    },
}


async def _seed_hold(conn, hold):
    await conn.execute(
        text("INSERT INTO hold (hold_id, user_id, event_id, status, held_until, extension_count, version) "
             "VALUES (:h, :u, :e, 'HELD', :t, 0, 1)"),
        {"h": hold, "u": USER_A, "e": uuid.uuid4(), "t": NOW},
    )


INSERT_ORDER = text(
    "INSERT INTO orders (order_id, hold_id, user_id, status, total_minor, currency, payment_attempts, version, created_at) "
    "VALUES (:o, :h, :u, :s, 4600, 'ARS', 1, 1, :t)"
)


@pytest.mark.asyncio
@pytest.mark.parametrize("table", sorted(EXPECTED))
async def test_columnas_y_tipos(engine, table):
    """GIVEN la migración aplicada WHEN se inspecciona {table} THEN tiene las columnas y tipos de D4 (con motivo de fallo en orders)"""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'ticketing' AND table_name = :t"), {"t": table},
        )
        assert {r[0]: (r[1], r[2]) for r in rows} == EXPECTED[table]


@pytest.mark.asyncio
async def test_una_orden_por_hold_y_estados_acotados(engine):
    """
    GIVEN una orden para un hold
    WHEN se inserta otra orden para el mismo hold, o con un estado inválido
    THEN ambas fallan (UNIQUE sobre hold_id y CHECK de estado); EXPIRED y FAILED_LATE_PAYMENT sí se aceptan
    """
    hold = uuid.uuid4()
    async with engine.begin() as conn:
        await _seed_hold(conn, hold)
        await conn.execute(INSERT_ORDER, {"o": uuid.uuid4(), "h": hold, "u": USER_A, "s": "PENDING_PAYMENT", "t": NOW})
    for status in ("PENDING_PAYMENT", "ROTO"):
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(INSERT_ORDER, {"o": uuid.uuid4(), "h": hold, "u": USER_A, "s": status, "t": NOW})
    for status in ("EXPIRED", "FAILED_LATE_PAYMENT", "PAID", "FAILED"):
        other = uuid.uuid4()
        async with engine.begin() as conn:
            await _seed_hold(conn, other)
            await conn.execute(INSERT_ORDER, {"o": uuid.uuid4(), "h": other, "u": USER_A, "s": status, "t": NOW})


@pytest.mark.asyncio
async def test_ticket_exige_asiento_o_zona_y_refund_tiene_pk_y_fk_a_la_orden(engine):
    """
    GIVEN una orden
    WHEN se inserta un ticket sin asiento ni zona, y un refund repetido
    THEN el ticket vacío viola el CHECK; varios tickets de zona conviven; el refund repetido viola la PK
    """
    hold, order = uuid.uuid4(), uuid.uuid4()
    async with engine.begin() as conn:
        await _seed_hold(conn, hold)
        await conn.execute(INSERT_ORDER, {"o": order, "h": hold, "u": USER_A, "s": "PAID", "t": NOW})
    ticket = text("INSERT INTO ticket (ticket_id, order_id, seat_id, zone_id, status) VALUES (:t, :o, :s, :z, 'ISSUED')")
    zone = uuid.uuid4()
    async with engine.begin() as conn:
        for _ in range(3):
            await conn.execute(ticket, {"t": uuid.uuid4(), "o": order, "s": None, "z": zone})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(ticket, {"t": uuid.uuid4(), "o": order, "s": None, "z": None})

    refund = text("INSERT INTO refund (refund_id, order_id, payment_id, status, reason, created_at) "
                  "VALUES (:r, :o, 'pay-1', 'REQUESTED', 'FAILED_LATE_PAYMENT', :t)")
    rid = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(refund, {"r": rid, "o": order, "t": NOW})
    for params in ({"r": rid, "o": order}, {"r": uuid.uuid4(), "o": uuid.uuid4()}):  # PK repetida; orden inexistente
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(refund, {**params, "t": NOW})


@pytest.mark.asyncio
async def test_hay_un_indice_parcial_para_el_reintento_de_pagos(engine):
    """GIVEN la tabla orders WHEN se consultan sus índices THEN existe ix_orders_payment_retry parcial sobre las órdenes pendientes sin pago"""
    async with engine.connect() as conn:
        definition = await conn.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'ticketing' AND indexname = 'ix_orders_payment_retry'")
        )
    assert definition and "PENDING_PAYMENT" in definition and "payment_id IS NULL" in definition

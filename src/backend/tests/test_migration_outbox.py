"""Tarea 7.2: migración de outbox e inbox (D9)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

OUTBOX = {
    "id": ("uuid", "NO"), "seq": ("bigint", "NO"), "aggregate_id": ("text", "NO"), "type": ("text", "NO"), "payload": ("jsonb", "NO"),
    "trace_id": ("text", "NO"), "created_at": ("timestamp with time zone", "NO"),
    "published_at": ("timestamp with time zone", "YES"), "attempts": ("integer", "NO"), "last_error": ("text", "YES"),
}
INBOX = {"message_id": ("text", "NO"), "consumer": ("text", "NO"), "received_at": ("timestamp with time zone", "NO")}
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


async def _columns(engine, table):
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'ticketing' AND table_name = :t"), {"t": table},
        )
        return {r[0]: (r[1], r[2]) for r in rows}


@pytest.mark.asyncio
async def test_columnas_de_outbox_e_inbox(engine):
    """
    GIVEN la migración aplicada
    WHEN se inspeccionan outbox e inbox
    THEN tienen las columnas de D9 (más trace_id y last_error) con sus tipos
    """
    assert await _columns(engine, "outbox") == OUTBOX
    assert await _columns(engine, "inbox") == INBOX


@pytest.mark.asyncio
async def test_la_clave_primaria_de_inbox_es_message_id_y_consumer(engine):
    """
    GIVEN un mensaje ya recibido por un consumidor
    WHEN se inserta el mismo (message_id, consumer) o el mismo mensaje para otro consumidor
    THEN el duplicado exacto falla y el otro consumidor lo acepta
    """
    insert = text("INSERT INTO inbox (message_id, consumer, received_at) VALUES (:m, :c, :t)")
    message = str(uuid.uuid4())
    async with engine.begin() as conn:
        await conn.execute(insert, {"m": message, "c": "ticketing", "t": NOW})
        await conn.execute(insert, {"m": message, "c": "otro", "t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(insert, {"m": message, "c": "ticketing", "t": NOW})


@pytest.mark.asyncio
async def test_hay_un_indice_parcial_de_pendientes(engine):
    """
    GIVEN la tabla outbox
    WHEN se consultan sus índices
    THEN existe un índice parcial sobre las filas sin publicar (published_at IS NULL) para el polling del relay
    """
    async with engine.connect() as conn:
        definition = await conn.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'ticketing' AND tablename = 'outbox' "
                 "AND indexname = 'ix_outbox_pending'")
        )
    assert definition and "published_at IS NULL" in definition

"""Tarea 6.1: migración de idempotency_key (D4, D6)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.support_ticketing import USER_A, only_ticketing

pytestmark = only_ticketing

COLUMNS = {
    "user_id": ("uuid", "NO"),
    "method": ("text", "NO"),
    "route": ("text", "NO"),
    "key": ("text", "NO"),
    "request_hash": ("text", "NO"),
    "status": ("text", "NO"),
    "response_status": ("integer", "YES"),
    "response_body": ("jsonb", "YES"),
    "locked_until": ("timestamp with time zone", "NO"),
    "created_at": ("timestamp with time zone", "NO"),
}
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
INSERT = text(
    "INSERT INTO idempotency_key (user_id, method, route, key, request_hash, status, locked_until, created_at) "
    "VALUES (:u, 'POST', :r, :k, 'h', 'IN_PROGRESS', :t, :t)"
)


@pytest.mark.asyncio
async def test_columnas_tipos_y_clave_primaria(engine):
    """
    GIVEN la migración aplicada
    WHEN se inspeccionan las columnas y la clave primaria de idempotency_key
    THEN coinciden con D4 (tipos y nulabilidad) y la PK es (user_id, method, route, key)
    """
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'ticketing' AND table_name = 'idempotency_key'")
        )
        found = {r[0]: (r[1], r[2]) for r in rows}
        pk = (
            await conn.execute(
                text("SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                     "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = 'ticketing.idempotency_key'::regclass "
                     "AND i.indisprimary ORDER BY array_position(i.indkey::int[], a.attnum::int)")
            )
        ).scalars().all()
    assert found == COLUMNS
    assert pk == ["user_id", "method", "route", "key"]


@pytest.mark.asyncio
async def test_la_misma_clave_solo_se_inserta_una_vez_por_usuario_metodo_y_ruta(engine):
    """
    GIVEN una clave K insertada para un usuario y una ruta
    WHEN se repite el INSERT, o se usa otro usuario u otra ruta
    THEN el duplicado exacto falla y los otros se aceptan; el estado inválido se rechaza por CHECK
    """
    user, key = USER_A, str(uuid.uuid4())
    async with engine.begin() as conn:
        await conn.execute(INSERT, {"u": user, "r": "/holds", "k": key, "t": NOW})
        await conn.execute(INSERT, {"u": str(uuid.uuid4()), "r": "/holds", "k": key, "t": NOW})
        await conn.execute(INSERT, {"u": user, "r": "/orders", "k": key, "t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(INSERT, {"u": user, "r": "/holds", "k": key, "t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE idempotency_key SET status = 'ROTO'"))

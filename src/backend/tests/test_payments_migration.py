"""Tarea 8.5: migración del esquema payments (D11): payment, refund, webhook_event, outbox e inbox."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.support_payments import only_payments

pytestmark = only_payments

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
EXPECTED = {
    "payment": {
        "payment_id": ("uuid", "NO"), "order_id": ("uuid", "NO"), "amount_minor": ("bigint", "NO"),
        "currency": ("character", "NO"), "status": ("text", "NO"), "idempotency_key": ("text", "NO"),
        "request_hash": ("text", "NO"), "gateway_ref": ("text", "YES"), "version": ("integer", "NO"),
        "created_at": ("timestamp with time zone", "NO"),
    },
    "refund": {
        "refund_id": ("uuid", "NO"), "payment_id": ("uuid", "NO"), "status": ("text", "NO"), "reason": ("text", "YES"),
        "created_at": ("timestamp with time zone", "NO"), "attempts": ("integer", "NO"),
        "next_attempt_at": ("timestamp with time zone", "YES"),
    },
    "webhook_event": {"event_id": ("text", "NO"), "received_at": ("timestamp with time zone", "NO")},
    "outbox": {
        "id": ("uuid", "NO"), "seq": ("bigint", "NO"), "aggregate_id": ("text", "NO"), "type": ("text", "NO"),
        "payload": ("jsonb", "NO"), "trace_id": ("text", "NO"), "created_at": ("timestamp with time zone", "NO"),
        "published_at": ("timestamp with time zone", "YES"), "attempts": ("integer", "NO"), "last_error": ("text", "YES"),
    },
    "inbox": {"message_id": ("text", "NO"), "consumer": ("text", "NO"), "received_at": ("timestamp with time zone", "NO")},
}
INSERT_PAYMENT = text(
    "INSERT INTO payment (payment_id, order_id, amount_minor, currency, status, idempotency_key, request_hash, version, created_at) "
    "VALUES (:p, :o, 100, 'ARS', :s, :k, 'h', 1, :t)"
)


@pytest.mark.asyncio
@pytest.mark.parametrize("table", sorted(EXPECTED))
async def test_columnas_y_tipos_del_esquema_payments(engine, table):
    """GIVEN la migración aplicada WHEN se inspecciona {table} THEN tiene las columnas y tipos de D11"""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'payments' AND table_name = :t"), {"t": table},
        )
        found = {r[0]: (r[1], r[2]) for r in rows}
    assert found == EXPECTED[table]


@pytest.mark.asyncio
async def test_la_idempotency_key_del_pago_es_unica_y_el_estado_esta_acotado(engine):
    """
    GIVEN un pago con la clave K
    WHEN se inserta otro con la misma clave, o con un estado inválido
    THEN ambos fallan (UNIQUE y CHECK); el estado UNKNOWN sí se acepta
    """
    key = str(uuid.uuid4())
    async with engine.begin() as conn:
        await conn.execute(INSERT_PAYMENT, {"p": uuid.uuid4(), "o": uuid.uuid4(), "s": "UNKNOWN", "k": key, "t": NOW})
    for status in ("PENDING", "ROTO"):
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(INSERT_PAYMENT, {"p": uuid.uuid4(), "o": uuid.uuid4(), "s": status, "k": key, "t": NOW})


@pytest.mark.asyncio
async def test_un_refund_puede_referir_un_pago_inexistente_y_refund_id_es_clave(engine):
    """
    GIVEN un refund de un payment_id que no existe (PAYMENT_NOT_FOUND)
    WHEN se inserta, y se repite el mismo refund_id
    THEN la primera inserción funciona (sin FK) y la repetición falla por la PK
    """
    insert = text("INSERT INTO refund (refund_id, payment_id, status, created_at) VALUES (:r, :p, 'PENDING', :t)")
    refund = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(insert, {"r": refund, "p": uuid.uuid4(), "t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(insert, {"r": refund, "p": uuid.uuid4(), "t": NOW})


@pytest.mark.asyncio
async def test_webhook_event_deduplica_por_event_id_y_outbox_tiene_indice_de_pendientes(engine):
    """GIVEN webhook_event y outbox WHEN se repite un event_id y se consultan los índices THEN falla por PK y existe ix_outbox_pending"""
    insert = text("INSERT INTO webhook_event (event_id, received_at) VALUES ('evt-1', :t)")
    async with engine.begin() as conn:
        await conn.execute(insert, {"t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(insert, {"t": NOW})
    async with engine.connect() as conn:
        definition = await conn.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'payments' AND indexname = 'ix_outbox_pending'")
        )
    assert definition and "published_at IS NULL" in definition


@pytest.mark.asyncio
async def test_el_estado_del_refund_es_pending_completed_o_failed_y_hay_indice_de_pendientes(engine):
    """
    GIVEN la migración que renombra REQUESTED a PENDING
    WHEN se inserta un refund con estado REQUESTED, o se consultan los índices
    THEN el estado viejo se rechaza por CHECK y existe un índice parcial de refunds PENDING para retomarlos
    """
    insert = text("INSERT INTO refund (refund_id, payment_id, status, created_at) VALUES (:r, :p, :s, :t)")
    for status in ("PENDING", "COMPLETED", "FAILED"):
        async with engine.begin() as conn:
            await conn.execute(insert, {"r": uuid.uuid4(), "p": uuid.uuid4(), "s": status, "t": NOW})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(insert, {"r": uuid.uuid4(), "p": uuid.uuid4(), "s": "REQUESTED", "t": NOW})
    async with engine.connect() as conn:
        definition = await conn.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'payments' AND indexname = 'ix_refund_pending'")
        )
    assert definition and "PENDING" in definition


@pytest.mark.asyncio
async def test_el_refund_registra_intentos_y_el_proximo_reintento(engine):
    """GIVEN la migración 0004 WHEN se inspeccionan las columnas de refund THEN existen attempts (entero) y next_attempt_at (nullable)"""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'payments' AND table_name = 'refund' "
                 "AND column_name IN ('attempts', 'next_attempt_at')")
        )
        found = {r[0]: (r[1], r[2]) for r in rows}
    assert found == {"attempts": ("integer", "NO"), "next_attempt_at": ("timestamp with time zone", "YES")}


@pytest.mark.asyncio
async def test_solo_un_refund_no_fallido_por_pago(engine):
    """
    GIVEN el índice único parcial uq_refund_active (payment_id) para estados distintos de FAILED
    WHEN se insertan refunds del mismo pago
    THEN dos PENDING o PENDING + COMPLETED violan el índice; varios FAILED, o FAILED + uno activo, conviven
    """
    insert = text("INSERT INTO refund (refund_id, payment_id, status, created_at) VALUES (:r, :p, :s, :t)")
    payment = uuid.uuid4()

    async def add(status, pay=payment):
        async with engine.begin() as conn:
            await conn.execute(insert, {"r": uuid.uuid4(), "p": pay, "s": status, "t": NOW})

    await add("FAILED")
    await add("FAILED")
    await add("PENDING")
    for status in ("PENDING", "COMPLETED"):
        with pytest.raises(IntegrityError):
            await add(status)
    await add("FAILED")  # un fallido más no molesta
    other = uuid.uuid4()
    await add("COMPLETED", other)
    with pytest.raises(IntegrityError):
        await add("PENDING", other)

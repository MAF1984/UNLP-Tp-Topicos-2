"""Tests de migración 0008 (flujo de devoluciones, índice único parcial de refund activo, auditoría y starts_at)."""

import asyncio
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.shared import pg_harness


@pytest.mark.asyncio
async def test_migracion_0008_crea_columnas_checks_indice_unico_y_auditoria(engine) -> None:
    """
    GIVEN la migración 0008 aplicada
    WHEN se insertan refunds sobre una misma orden
    THEN uq_refund_active_order impide dos refunds activos en paralelo, pero permite crear uno nuevo tras REJECTED o FAILED
    """
    hold_id, order_id, user_id, event_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO hold (hold_id, user_id, event_id, status, held_until) "
                "VALUES (:h, :u, :e, 'SOLD', now())"
            ),
            {"h": hold_id, "u": user_id, "e": event_id},
        )
        await conn.execute(
            text(
                "INSERT INTO orders (order_id, hold_id, user_id, status, total_minor, currency, payment_id, created_at) "
                "VALUES (:o, :h, :u, 'PAID', 1000, 'ARS', 'pay-1', now())"
            ),
            {"o": order_id, "h": hold_id, "u": user_id},
        )
        r1 = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO refund (refund_id, order_id, payment_id, user_id, event_id, status, kind, created_at) "
                "VALUES (:r, :o, 'pay-1', :u, :e, 'REQUESTED', 'CUSTOMER_REQUEST', now())"
            ),
            {"r": r1, "o": order_id, "u": user_id, "e": event_id},
        )
        await conn.execute(
            text(
                "INSERT INTO refund_audit_log (audit_id, refund_id, order_id, actor_id, actor_role, action, note, created_at) "
                "VALUES (:a, :r, :o, :u, 'client', 'REQUESTED', 'Motivo', now())"
            ),
            {"a": uuid.uuid4(), "r": r1, "o": order_id, "u": user_id},
        )

    # Segundo refund activo simultáneo sobre la misma orden -> IntegrityError por uq_refund_active_order
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO refund (refund_id, order_id, payment_id, status, kind, created_at) "
                    "VALUES (:r, :o, 'pay-1', 'REFUND_IN_PROGRESS', 'CUSTOMER_REQUEST', now())"
                ),
                {"r": uuid.uuid4(), "o": order_id},
            )

    # Tras rechazar r1, sí se permite crear un nuevo refund activo r2
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE refund SET status = 'REJECTED' WHERE refund_id = :r"), {"r": r1})
        await conn.execute(
            text(
                "INSERT INTO refund (refund_id, order_id, payment_id, status, kind, created_at) "
                "VALUES (:r, :o, 'pay-1', 'REQUESTED', 'CUSTOMER_REQUEST', now())"
            ),
            {"r": uuid.uuid4(), "o": order_id},
        )


def test_migracion_0008_migra_requested_previos_y_revierte_limpio() -> None:
    """
    GIVEN una base en revisión 0007 con un refund previo en estado REQUESTED (pago tardío de Etapa I)
    WHEN se aplica upgrade a head (0008) y luego downgrade a 0007 y upgrade nuevamente
    THEN el refund previo pasa a REFUND_IN_PROGRESS con kind='LATE_PAYMENT' y el ciclo downgrade/upgrade no falla
    """
    from alembic import command
    from alembic.config import Config

    admin_url = pg_harness.admin_url()
    db_name = f"ticketing_mig_0008_{uuid.uuid4().hex[:8]}"
    url = pg_harness.swap_database(admin_url, db_name)

    async def _admin_exec(sql: str) -> None:
        eng = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with eng.connect() as conn:
                await conn.execute(text(sql))
        finally:
            await eng.dispose()

    root = pg_harness.service_root("ticketing")
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))

    asyncio.run(_admin_exec(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
    asyncio.run(_admin_exec(f'CREATE DATABASE "{db_name}"'))
    previous = os.environ.get("ALEMBIC_URL")
    os.environ["ALEMBIC_URL"] = url
    try:
        command.upgrade(cfg, "0007")

        async def _seed_legacy_refund() -> uuid.UUID:
            eng = create_async_engine(url)
            hold_id, order_id, refund_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            try:
                async with eng.begin() as conn:
                    await conn.execute(text("SET search_path TO ticketing"))
                    await conn.execute(
                        text(
                            "INSERT INTO hold (hold_id, user_id, event_id, status, held_until) "
                            "VALUES (:h, :u, :e, 'EXPIRED', now())"
                        ),
                        {"h": hold_id, "u": uuid.uuid4(), "e": uuid.uuid4()},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO orders (order_id, hold_id, user_id, status, total_minor, currency, payment_id, created_at) "
                            "VALUES (:o, :h, :u, 'FAILED_LATE_PAYMENT', 1000, 'ARS', 'pay-old', now())"
                        ),
                        {"o": order_id, "h": hold_id, "u": uuid.uuid4()},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO refund (refund_id, order_id, payment_id, status, reason, created_at) "
                            "VALUES (:r, :o, 'pay-old', 'REQUESTED', 'FAILED_LATE_PAYMENT', now())"
                        ),
                        {"r": refund_id, "o": order_id},
                    )
                return refund_id
            finally:
                await eng.dispose()

        legacy_id = asyncio.run(_seed_legacy_refund())
        command.upgrade(cfg, "head")

        async def _check_migrated() -> tuple[str, str]:
            eng = create_async_engine(url)
            try:
                async with eng.connect() as conn:
                    await conn.execute(text("SET search_path TO ticketing"))
                    row = (
                        await conn.execute(
                            text("SELECT status, kind FROM refund WHERE refund_id = :r"),
                            {"r": legacy_id},
                        )
                    ).one()
                    return str(row[0]), str(row[1])
            finally:
                await eng.dispose()

        assert asyncio.run(_check_migrated()) == ("REFUND_IN_PROGRESS", "LATE_PAYMENT")
        command.downgrade(cfg, "0007")
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_URL", None)
        else:
            os.environ["ALEMBIC_URL"] = previous
        asyncio.run(_admin_exec(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))

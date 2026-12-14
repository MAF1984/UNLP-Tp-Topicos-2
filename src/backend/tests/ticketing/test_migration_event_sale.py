"""Migraciones 0006 (design D9, D10) y 0007 (requires_queue): event_sale, zone_inventory.capacity_event_at e ix_orders_user_created."""

import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.shared import pg_harness

EVENT_SALE = {
    "event_id": ("uuid", "NO"),
    "status": ("text", "NO"),
    "last_event_at": ("timestamp with time zone", "NO"),
    "updated_at": ("timestamp with time zone", "NO"),
    "requires_queue": ("boolean", "NO"),  # 0007: sala de espera virtual
    "queue_event_at": ("timestamp with time zone", "YES"),
    "starts_at": ("timestamp with time zone", "YES"),  # 0008: ventana de devoluciones (ADR 008)
}


async def _columns(engine, table):
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                 "WHERE table_schema = 'ticketing' AND table_name = :t"), {"t": table},
        )
        return {r[0]: (r[1], r[2]) for r in rows}


@pytest.mark.asyncio
async def test_event_sale_tiene_las_columnas_de_d9(engine):
    """
    GIVEN la migración aplicada
    WHEN se inspecciona event_sale
    THEN tiene event_id (PK), status, last_event_at, updated_at y los campos de la cola, y solo admite ON_SALE o CANCELLED
    """
    assert await _columns(engine, "event_sale") == EVENT_SALE
    insert = text("INSERT INTO event_sale (event_id, status, last_event_at, updated_at) "
                  "VALUES (gen_random_uuid(), :s, now(), now())")
    async with engine.begin() as conn:
        await conn.execute(insert, {"s": "ON_SALE"})
        await conn.execute(insert, {"s": "CANCELLED"})
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(insert, {"s": "OTRO"})
    async with engine.connect() as conn:
        pk = await conn.scalar(text(
            "SELECT string_agg(a.attname, ',') FROM pg_index i JOIN pg_attribute a "
            "ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = 'ticketing.event_sale'::regclass AND i.indisprimary"))
    assert pk == "event_id"


@pytest.mark.asyncio
async def test_zone_inventory_tiene_capacity_event_at_nullable(engine):
    columns = await _columns(engine, "zone_inventory")
    assert columns["capacity_event_at"] == ("timestamp with time zone", "YES")


@pytest.mark.asyncio
async def test_indice_de_ordenes_por_usuario_y_fecha(engine):
    """
    GIVEN la migración aplicada
    WHEN se consulta el índice de GET /orders
    THEN ix_orders_user_created cubre (user_id, created_at DESC, order_id DESC)
    """
    async with engine.connect() as conn:
        definition = await conn.scalar(text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'ticketing' AND indexname = 'ix_orders_user_created'"))
    assert definition is not None
    assert "(user_id, created_at DESC, order_id DESC)" in definition


def test_el_downgrade_revierte_la_migracion():
    """
    GIVEN una base nueva migrada a head
    WHEN se hace downgrade a 0005
    THEN event_sale, capacity_event_at e ix_orders_user_created desaparecen y un nuevo upgrade los recrea
    """
    from alembic import command
    from alembic.config import Config

    admin = pg_harness.admin_url()
    name = "ticketera_downgrade_0006"
    url = pg_harness.swap_database(admin, name)

    async def run(sql: str) -> None:
        eng = create_async_engine(admin, isolation_level="AUTOCOMMIT")
        async with eng.connect() as conn:
            await conn.execute(text(sql))
        await eng.dispose()

    async def state() -> tuple[bool, bool, bool]:
        eng = create_async_engine(url)
        async with eng.connect() as conn:
            table = await conn.scalar(text("SELECT to_regclass('ticketing.event_sale') IS NOT NULL"))
            column = await conn.scalar(text(
                "SELECT count(*) > 0 FROM information_schema.columns WHERE table_schema = 'ticketing' "
                "AND table_name = 'zone_inventory' AND column_name = 'capacity_event_at'"))
            index = await conn.scalar(text("SELECT to_regclass('ticketing.ix_orders_user_created') IS NOT NULL"))
        await eng.dispose()
        return bool(table), bool(column), bool(index)

    root = pg_harness.service_root("ticketing")
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    previous = os.environ.get("ALEMBIC_URL")
    os.environ["ALEMBIC_URL"] = url
    asyncio.run(run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    asyncio.run(run(f'CREATE DATABASE "{name}"'))
    try:
        command.upgrade(cfg, "head")
        assert asyncio.run(state()) == (True, True, True)
        command.downgrade(cfg, "0005")
        assert asyncio.run(state()) == (False, False, False)
        command.upgrade(cfg, "head")
        assert asyncio.run(state()) == (True, True, True)
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_URL", None)
        else:
            os.environ["ALEMBIC_URL"] = previous
        asyncio.run(run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.mark.asyncio
async def test_requires_queue_es_false_por_defecto_y_la_linea_de_tiempo_del_flag_es_nullable(engine):
    """
    GIVEN la migración 0007 aplicada
    WHEN se inserta un event_sale sin indicar `requires_queue`
    THEN el flag vale false y `queue_event_at` queda nulo
    """
    async with engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO event_sale (event_id, status, last_event_at, updated_at) "
            "VALUES ('00000000-0000-0000-0000-0000000000f7', 'ON_SALE', now(), now())"))
    async with engine.connect() as conn:
        row = (await conn.execute(text(
            "SELECT requires_queue, queue_event_at FROM event_sale "
            "WHERE event_id = '00000000-0000-0000-0000-0000000000f7'"))).one()
    assert (row.requires_queue, row.queue_event_at) == (False, None)


def test_el_downgrade_de_0007_quita_el_flag_y_el_upgrade_lo_recrea():
    from alembic import command
    from alembic.config import Config

    admin = pg_harness.admin_url()
    name = "ticketera_downgrade_0007"
    url = pg_harness.swap_database(admin, name)

    async def run(sql: str) -> None:
        eng = create_async_engine(admin, isolation_level="AUTOCOMMIT")
        async with eng.connect() as conn:
            await conn.execute(text(sql))
        await eng.dispose()

    async def has_flag() -> bool:
        eng = create_async_engine(url)
        async with eng.connect() as conn:
            found = await conn.scalar(text(
                "SELECT count(*) = 2 FROM information_schema.columns WHERE table_schema = 'ticketing' "
                "AND table_name = 'event_sale' AND column_name IN ('requires_queue', 'queue_event_at')"))
        await eng.dispose()
        return bool(found)

    root = pg_harness.service_root("ticketing")
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    previous = os.environ.get("ALEMBIC_URL")
    os.environ["ALEMBIC_URL"] = url
    asyncio.run(run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    asyncio.run(run(f'CREATE DATABASE "{name}"'))
    try:
        command.upgrade(cfg, "head")
        assert asyncio.run(has_flag()) is True
        command.downgrade(cfg, "0006")
        assert asyncio.run(has_flag()) is False
        command.upgrade(cfg, "head")
        assert asyncio.run(has_flag()) is True
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_URL", None)
        else:
            os.environ["ALEMBIC_URL"] = previous
        asyncio.run(run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))

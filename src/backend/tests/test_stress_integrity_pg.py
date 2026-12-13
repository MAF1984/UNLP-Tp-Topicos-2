"""Comprobaciones SQL de integridad de la prueba de estrés (change 14-stress-test-rnf, ADR 012).

`scripts/stress/integrity.sql` devuelve una fila `(check_name, detail)` por cada violación: sin filas, la corrida es
íntegra. Se prueba contra una base temporal con las tablas mínimas que toca el SQL; una guarda verifica que esas
tablas y columnas existen en las migraciones reales, para detectar deriva del esquema.
"""

import re
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from shared.pg_harness import admin_url, swap_database
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[3]
SQL_FILE = ROOT / "scripts/stress/integrity.sql"
DB_NAME = "ticketera_stress_integrity"
BACKEND = ROOT / "src/backend"



def pg_test(fn):
    """Test que usa PostgreSQL real: se omite en local si no hay base (ver conftest.py) y corre en el loop de asyncio."""
    return pytest.mark.integration(pytest.mark.asyncio(fn))

DDL = [
    "CREATE SCHEMA ticketing",
    "CREATE SCHEMA payments",
    "CREATE SCHEMA catalog",
    "CREATE TABLE ticketing.seat_allocation (hold_id uuid, event_id uuid, seat_id uuid, status text)",
    "CREATE TABLE ticketing.zone_inventory (zone_id uuid PRIMARY KEY, capacity integer, available integer)",
    "CREATE TABLE ticketing.zone_hold (hold_id uuid, zone_id uuid, qty integer, status text)",
    "CREATE TABLE ticketing.outbox (type text, created_at timestamptz, published_at timestamptz)",
    "CREATE TABLE payments.outbox (type text, created_at timestamptz, published_at timestamptz)",
    "CREATE TABLE catalog.outbox (event_type text, created_at timestamptz, published_at timestamptz)",
]


@pytest_asyncio.fixture
async def conn():
    url = admin_url()
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as c:
        await c.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
        await c.execute(text(f'CREATE DATABASE "{DB_NAME}"'))
    engine = create_async_engine(swap_database(url, DB_NAME), isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        for statement in DDL:
            await connection.exec_driver_sql(statement)
        yield connection
    await engine.dispose()
    async with admin.connect() as c:
        await c.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
    await admin.dispose()


async def run_checks(connection, *, since: str | None = None, max_lag_s: int | None = None) -> list[tuple[str, str]]:
    """Ejecuta el archivo SQL con los mismos parámetros que usa el lanzador (`set_config`) y devuelve las violaciones."""
    for key, value in (("stress.since", since), ("stress.max_lag_s", max_lag_s)):
        if value is not None:
            await connection.execute(text("SELECT set_config(:k, :v, false)"), {"k": key, "v": str(value)})
    result = await connection.exec_driver_sql(SQL_FILE.read_text(encoding="utf-8"))
    return [(row[0], row[1]) for row in result.all()]


async def seed_outbox(connection, schema: str, *, published_after_s: float | None, kind: str = "evento", n: int = 1):
    column = "event_type" if schema == "catalog" else "type"
    published = "NULL" if published_after_s is None else f"now() + interval '{published_after_s} seconds'"
    for _ in range(n):
        await connection.exec_driver_sql(
            f"INSERT INTO {schema}.outbox ({column}, created_at, published_at) VALUES ('{kind}', now(), {published})"
        )


@pg_test
async def test_una_base_integra_no_devuelve_violaciones(conn) -> None:
    event, seat, zone, hold = uuid4(), uuid4(), uuid4(), uuid4()
    await conn.exec_driver_sql(
        f"INSERT INTO ticketing.seat_allocation VALUES ('{hold}', '{event}', '{seat}', 'SOLD'), "
        f"('{uuid4()}', '{event}', '{seat}', 'RELEASED')"  # una liberada no cuenta como activa
    )
    await conn.exec_driver_sql(f"INSERT INTO ticketing.zone_inventory VALUES ('{zone}', 50, 20)")
    await conn.exec_driver_sql(
        f"INSERT INTO ticketing.zone_hold VALUES ('{uuid4()}', '{zone}', 10, 'HELD'), ('{uuid4()}', '{zone}', 20, 'SOLD'), "
        f"('{uuid4()}', '{zone}', 5, 'EXPIRED')"  # una expirada ya devolvió su lugar
    )
    for schema in ("ticketing", "payments", "catalog"):
        await seed_outbox(conn, schema, published_after_s=2, n=5)

    assert await run_checks(conn, since="1970-01-01") == []


@pg_test
async def test_detecta_una_doble_asignacion_activa_del_mismo_asiento(conn) -> None:
    event, seat = uuid4(), uuid4()
    await conn.exec_driver_sql(
        f"INSERT INTO ticketing.seat_allocation VALUES ('{uuid4()}', '{event}', '{seat}', 'HELD'), "
        f"('{uuid4()}', '{event}', '{seat}', 'SOLD')"
    )

    violations = await run_checks(conn)

    assert [name for name, _ in violations] == ["double_sale"]
    assert str(event) in violations[0][1] and str(seat) in violations[0][1]


@pg_test
async def test_detecta_una_zona_que_no_cierra_y_nombra_cada_termino(conn) -> None:
    zone = uuid4()
    await conn.exec_driver_sql(f"INSERT INTO ticketing.zone_inventory VALUES ('{zone}', 50, 10)")
    await conn.exec_driver_sql(
        f"INSERT INTO ticketing.zone_hold VALUES ('{uuid4()}', '{zone}', 20, 'HELD'), ('{uuid4()}', '{zone}', 25, 'SOLD')"
    )

    violations = await run_checks(conn)

    assert [name for name, _ in violations] == ["zone_capacity"]
    detail = violations[0][1]
    assert str(zone) in detail and "capacity=50" in detail and "available=10" in detail
    assert "held=20" in detail and "sold=25" in detail


@pg_test
async def test_una_zona_sin_holds_cierra_si_todo_esta_disponible(conn) -> None:
    await conn.exec_driver_sql(f"INSERT INTO ticketing.zone_inventory VALUES ('{uuid4()}', 50, 50)")

    assert await run_checks(conn) == []


@pg_test
async def test_detecta_filas_de_outbox_sin_publicar_por_servicio_y_tipo(conn) -> None:
    await seed_outbox(conn, "ticketing", published_after_s=None, kind="ticketing.hold.created.v1", n=3)
    await seed_outbox(conn, "catalog", published_after_s=None, kind="catalog.event.published.v1")
    await seed_outbox(conn, "payments", published_after_s=1)

    violations = await run_checks(conn)

    assert {name for name, _ in violations} == {"outbox_pending"}
    details = " | ".join(detail for _, detail in violations)
    assert "ticketing" in details and "ticketing.hold.created.v1" in details and "3" in details
    assert "catalog" in details and "catalog.event.published.v1" in details
    assert "payments" not in details


@pg_test
async def test_detecta_un_lag_de_publicacion_de_12_s_en_ticketing(conn) -> None:
    await seed_outbox(conn, "ticketing", published_after_s=12, n=20)
    await seed_outbox(conn, "payments", published_after_s=2, n=20)

    violations = await run_checks(conn, since="1970-01-01")

    assert [name for name, _ in violations] == ["outbox_lag"]
    assert "ticketing" in violations[0][1] and "payments" not in violations[0][1]


@pg_test
async def test_el_lag_dentro_del_limite_pasa_y_el_limite_se_parametriza(conn) -> None:
    await seed_outbox(conn, "ticketing", published_after_s=2, n=20)

    assert await run_checks(conn, since="1970-01-01") == []
    assert [name for name, _ in await run_checks(conn, since="1970-01-01", max_lag_s=1)] == ["outbox_lag"]


@pg_test
async def test_el_lag_solo_considera_las_filas_creadas_durante_la_corrida(conn) -> None:
    await conn.exec_driver_sql(
        "INSERT INTO ticketing.outbox (type, created_at, published_at) "
        "VALUES ('viejo', now() - interval '1 day', now() - interval '1 day' + interval '60 seconds')"
    )

    assert await run_checks(conn, since="2999-01-01") == []
    assert [name for name, _ in await run_checks(conn, since="1970-01-01")] == ["outbox_lag"]


def test_cada_comprobacion_lee_un_solo_esquema() -> None:
    """GIVEN integrity.sql WHEN se separa por marcas `-- check:` THEN ningún bloque cruza esquemas de servicios."""
    blocks = re.split(r"^-- check:.*$", SQL_FILE.read_text(encoding="utf-8"), flags=re.M)[1:]

    assert len(blocks) >= 6
    for block in blocks:
        schemas = set(re.findall(r"\b(ticketing|payments|catalog)\.[a-z_]+", block))
        assert len(schemas) == 1, f"el bloque cruza esquemas {schemas}: {block[:80]}"


def test_las_tablas_y_columnas_que_usa_el_sql_existen_en_las_migraciones_reales() -> None:
    """GIVEN las migraciones WHEN se las lee THEN contienen lo que el SQL y el DDL de prueba suponen (guarda de deriva)."""

    def migrations(service: str) -> str:
        return "\n".join(p.read_text(encoding="utf-8") for p in (BACKEND / service / "alembic/versions").glob("*.py"))

    ticketing = migrations("ticketing")
    for fragment in ("CREATE TABLE seat_allocation", "CREATE TABLE zone_inventory", "CREATE TABLE zone_hold"):
        assert fragment in ticketing
    for column in ("capacity", "available", "qty", "status", "event_id", "seat_id", "zone_id"):
        assert re.search(rf"\b{column}\b", ticketing)
    for service in ("ticketing", "payments"):
        text_ = migrations(service)
        assert "CREATE TABLE outbox" in text_ and "published_at timestamptz" in text_ and "created_at" in text_
        assert re.search(r"\btype\s+text NOT NULL", text_)
    catalog = migrations("catalog")
    assert '"outbox"' in catalog and 'sa.Column("event_type"' in catalog and 'sa.Column("published_at"' in catalog

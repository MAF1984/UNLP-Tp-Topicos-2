"""Latencia de la búsqueda con un catálogo de 2.000 eventos publicados (ADR 012: p95 < 500 ms) y uso de índices."""

import random
import time
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _migration_url, _run_alembic
from catalog_app.application.search import SearchCriteria, SearchSort
from catalog_app.infrastructure.db.search import PostgresEventSearch
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

EVENTS = 2000
SEARCHES = 200
P95_BUDGET_SECONDS = 0.5
WORDS = [
    "jazz", "rock", "tango", "folklore", "ballet", "opera", "festival", "concierto", "teatro", "comedia", "show",
    "noche", "verano", "invierno", "gala", "recital", "cumbia", "blues", "metal", "clasica", "electronica", "pop",
    "stand", "magia", "circo", "danza", "musical", "infantil", "familia", "aniversario",
]
CATEGORIES = ["music", "theater", "sports", "comedy"]
CITIES = ["la plata", "rosario", "cordoba", "mendoza", "salta"]


@pytest_asyncio.fixture
async def catalog_of_2000():
    assert _run_alembic("upgrade", "head").returncode == 0
    admin = create_async_engine(_migration_url())
    async with admin.begin() as conn:
        await _cleanup(conn)
        await conn.execute(
            text(
                """
                INSERT INTO catalog.events (id, owner_id, title, description, category, status, starts_at, ends_at,
                    venue_name, venue_address, venue_city, participants, created_at, updated_at)
                SELECT gen_random_uuid(), gen_random_uuid(),
                    'SRCH PERF ' || (CAST(:words AS text[]))[1 + i % 30] || ' ' || (CAST(:words AS text[]))[1 + (i * 7) % 30] || ' ' || i,
                    'descripcion de ' || (CAST(:words AS text[]))[1 + (i * 3) % 30] || ' y ' || (CAST(:words AS text[]))[1 + (i * 11) % 30],
                    (CAST(:categories AS text[]))[1 + i % 4], 'PUBLISHED',
                    now() + (i || ' hours')::interval, now() + (i || ' hours')::interval + interval '3 hours',
                    'Estadio ' || (i % 20), 'Av 1', (CAST(:cities AS text[]))[1 + i % 5],
                    jsonb_build_array(jsonb_build_object('name', 'Banda ' || (CAST(:words AS text[]))[1 + (i * 13) % 30], 'role', 'x')),
                    now(), now()
                FROM generate_series(1, :n) AS i
                """
            ),
            {"words": WORDS, "categories": CATEGORIES, "cities": CITIES, "n": EVENTS},
        )
        await conn.execute(
            text(
                "INSERT INTO catalog.inventory_sections (id, event_id, name, section_type, price_cents, currency, "
                "capacity, max_per_order, created_at, updated_at) "
                "SELECT gen_random_uuid(), id, 'General', 'GENERAL', 1000 + (abs(hashtext(id::text)) % 100) * 1000, "
                "'ARS', 100, 4, now(), now() FROM catalog.events WHERE title LIKE 'SRCH PERF %'"
            )
        )
        await conn.execute(
            text(
                """
                INSERT INTO catalog.events (id, owner_id, title, description, category, status, starts_at, ends_at,
                    venue_name, venue_address, venue_city, participants, created_at, updated_at)
                SELECT gen_random_uuid(), gen_random_uuid(), 'SRCH PERF quetzalcoatl ' || i, 'x', 'music',
                    'PUBLISHED', now() + interval '5 days', now() + interval '6 days', 'Estadio', 'Av 1', 'la plata',
                    '[{"name": "Banda Rarisima", "role": "x"}]'::jsonb, now(), now()
                FROM generate_series(1, 3) AS i
                """
            )
        )
    async with admin.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        # VACUUM vacía la lista pendiente de los GIN (fastupdate) y ANALYZE actualiza las estadísticas del planner
        await conn.execute(text("VACUUM (ANALYZE) catalog.events"))
        await conn.execute(text("VACUUM (ANALYZE) catalog.inventory_sections"))
    yield admin
    async with admin.begin() as conn:
        await _cleanup(conn)
    await admin.dispose()


async def _cleanup(conn) -> None:
    await conn.execute(
        text(
            "DELETE FROM catalog.inventory_sections WHERE event_id IN "
            "(SELECT id FROM catalog.events WHERE title LIKE 'SRCH PERF %')"
        )
    )
    await conn.execute(text("DELETE FROM catalog.events WHERE title LIKE 'SRCH PERF %'"))


def _criteria(rng: random.Random) -> SearchCriteria:
    return SearchCriteria(
        q=rng.choice(WORDS) + (" " + rng.choice(WORDS) if rng.random() < 0.5 else ""),
        category=rng.choice(CATEGORIES) if rng.random() < 0.5 else None,
        city=rng.choice(CITIES) if rng.random() < 0.5 else None,
        starts_from=None,
        starts_to=None,
        min_price_cents=rng.choice([None, 10000, 30000]),
        max_price_cents=rng.choice([None, 60000, 90000]),
        organizer=None,
        participant=None,
        sort=SearchSort.RELEVANCE,
        page=1,
        page_size=20,
    )


@pytest.mark.asyncio
async def test_p95_de_200_busquedas_con_filtros_combinados_es_menor_a_500_ms(catalog_of_2000):
    rng = random.Random(7)
    engine = create_async_engine(_catalog_svc_url())
    elapsed: list[float] = []
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        for _ in range(SEARCHES):
            criteria = _criteria(rng)
            started = time.perf_counter()
            async with factory() as session:
                page = await PostgresEventSearch(session).search(criteria, now=datetime.now(UTC))
            elapsed.append(time.perf_counter() - started)
            assert page.total >= len(page.items)
    finally:
        await engine.dispose()

    elapsed.sort()
    p95 = elapsed[int(len(elapsed) * 0.95) - 1]
    print(f"\nbúsqueda: p50={elapsed[len(elapsed) // 2] * 1000:.1f} ms p95={p95 * 1000:.1f} ms max={elapsed[-1] * 1000:.1f} ms")
    assert p95 < P95_BUDGET_SECONDS


async def _explain_search(criteria: SearchCriteria) -> str:
    """Ejecuta la búsqueda real, captura su SQL de página y devuelve el plan de PostgreSQL para esa consulta."""
    engine = create_async_engine(_catalog_svc_url())
    captured: list[tuple[str, tuple]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        captured.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            await PostgresEventSearch(session).search(criteria, now=datetime.now(UTC))
        statement, parameters = next(c for c in reversed(captured) if "LIMIT" in c[0])
        async with engine.begin() as conn:
            rows = await conn.exec_driver_sql("EXPLAIN " + statement, parameters)
            return "\n".join(row[0] for row in rows)
    finally:
        await engine.dispose()


def _rare(**overrides) -> SearchCriteria:
    base = SearchCriteria(
        q=None, category=None, city=None, starts_from=None, starts_to=None, min_price_cents=None,
        max_price_cents=None, organizer=None, participant=None, sort=SearchSort.DATE, page=1, page_size=20,
    )
    return SearchCriteria(**{**base.__dict__, **overrides})


@pytest.mark.asyncio
async def test_un_texto_selectivo_usa_los_indices_gin_de_texto_y_de_titulo(catalog_of_2000):
    plan = await _explain_search(_rare(q="quetzalcoatl", sort=SearchSort.RELEVANCE))

    assert "ix_catalog_events_search_vector" in plan, plan
    assert "ix_catalog_events_title_trgm" in plan, plan


@pytest.mark.asyncio
async def test_un_participante_selectivo_usa_el_indice_de_trigramas(catalog_of_2000):
    plan = await _explain_search(_rare(participant="rarisima"))

    assert "ix_catalog_events_participants_trgm" in plan, plan

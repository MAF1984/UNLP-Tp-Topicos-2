"""Índice de texto de catalog.events (migración 0003): extensiones, configuración, trigger e índices con PostgreSQL real."""

import asyncio
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _migration_url, _run_alembic
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.integration

_INSERT = text(
    "INSERT INTO catalog.events (id, owner_id, title, description, category, status, starts_at, ends_at, "
    "venue_name, venue_address, venue_city, participants, created_at, updated_at) "
    "VALUES (:id, :owner, :title, :description, :category, 'DRAFT', now() + interval '10 days', "
    "now() + interval '11 days', :venue, 'Av 1', :city, CAST(:participants AS jsonb), now(), now())"
)


@pytest_asyncio.fixture
async def migrated():
    res = await asyncio.to_thread(_run_alembic, "upgrade", "head")
    assert res.returncode == 0, res.stderr


@pytest_asyncio.fixture
async def admin():
    engine = create_async_engine(_migration_url())
    yield engine
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM catalog.events WHERE title LIKE 'IDX %'"))
    await engine.dispose()


@pytest_asyncio.fixture
async def svc():
    engine = create_async_engine(_catalog_svc_url())
    yield engine
    await engine.dispose()


async def _insert(svc, **overrides) -> str:
    params = dict(
        id=uuid4(), owner=uuid4(), title="IDX base", description="", category="music", venue="Estadio",
        city="La Plata", participants="[]",
    )
    params.update(overrides)
    async with svc.begin() as conn:
        await conn.execute(_INSERT, params)
    return str(params["id"])


async def _vector(svc, event_id: str) -> tuple[str, str]:
    async with svc.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT search_vector::text, search_participants FROM catalog.events WHERE id = :id"),
                {"id": event_id},
            )
        ).one()
    return row[0], row[1]


@pytest.mark.asyncio
async def test_la_migracion_crea_extensiones_configuracion_funcion_columnas_trigger_e_indices(migrated, admin):
    async with admin.connect() as conn:
        ext = {
            r[0]: r[1]
            for r in await conn.execute(
                text(
                    "SELECT e.extname, n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
                    "WHERE e.extname IN ('pg_trgm', 'unaccent')"
                )
            )
        }
        config = (
            await conn.execute(text("SELECT count(*) FROM pg_ts_config WHERE cfgname = 'search_es'"))
        ).scalar_one()
        volatility = (
            await conn.execute(
                text(
                    "SELECT p.provolatile::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'catalog' AND p.proname = 'f_unaccent'"
                )
            )
        ).scalar_one()
        columns = {
            r[0]
            for r in await conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'catalog' AND table_name = 'events'"
                )
            )
        }
        trigger = (
            await conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_catalog_events_search' AND NOT tgisinternal")
            )
        ).scalar_one()
        indexes = {
            r[0]
            for r in await conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'catalog' AND tablename = 'events'")
            )
        }

    # las extensiones viven en `catalog`: el rol de runtime no tiene acceso a `public`
    assert ext == {"pg_trgm": "catalog", "unaccent": "catalog"}
    assert config == 1 and volatility == "i"
    assert {"search_vector", "search_participants"} <= columns
    assert trigger == 1
    assert {"ix_catalog_events_search_vector", "ix_catalog_events_title_trgm", "ix_catalog_events_participants_trgm"} <= indexes


@pytest.mark.asyncio
async def test_downgrade_quita_el_indice_sin_desinstalar_las_extensiones_y_el_reupgrade_rellena_las_filas(migrated, admin, svc):
    event_id = await _insert(svc, title="IDX Festival de Jazz")

    assert (await asyncio.to_thread(_run_alembic, "downgrade", "0002_outbox_relay_columns")).returncode == 0
    async with admin.connect() as conn:
        left = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'catalog' "
                    "AND table_name = 'events' AND column_name IN ('search_vector', 'search_participants')"
                )
            )
        ).scalar_one()
        ext = (
            await conn.execute(text("SELECT count(*) FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent')"))
        ).scalar_one()
    assert left == 0 and ext == 2

    assert (await asyncio.to_thread(_run_alembic, "upgrade", "head")).returncode == 0
    vector, _ = await _vector(svc, event_id)  # el backfill cubre las filas existentes
    assert "jazz" in vector


@pytest.mark.asyncio
async def test_el_trigger_calcula_el_vector_con_pesos_y_sin_acentos(migrated, admin, svc):
    event_id = await _insert(
        svc,
        title="IDX Festival de Música",
        description="Una noche de tango",
        category="musica",
        venue="Teatro Coliseo",
        city="Córdoba",
        participants=json.dumps([{"name": "Los Rockeros", "role": "banda"}]),
    )

    vector, participants = await _vector(svc, event_id)

    assert participants == "los rockeros"
    # título A, participantes B, categoría y sede C, descripción D (sin marca de peso); sin acentos y con stem español
    assert "'festival':2A" in vector
    assert "'rocker':" in vector and "'rocker':6B" in vector
    assert "'music':4A,7C" in vector  # "Música" del título (A) y la categoría "musica" (C) comparten lexema
    assert "'colise':9C" in vector and "'cordob':10C" in vector
    assert "'noch':12" in vector and "'noch':12C" not in vector and "'noch':12A" not in vector


@pytest.mark.asyncio
async def test_musica_con_y_sin_acento_producen_el_mismo_lexema(migrated, admin, svc):
    con = await _insert(svc, title="IDX Música")
    sin = await _insert(svc, title="IDX Musica")

    (v_con, _), (v_sin, _) = await _vector(svc, con), await _vector(svc, sin)

    assert v_con == v_sin


@pytest.mark.asyncio
async def test_editar_un_campo_indexado_recalcula_y_uno_no_indexado_conserva(migrated, admin, svc):
    event_id = await _insert(svc, title="IDX Rock Fest", participants=json.dumps([{"name": "Banda Uno", "role": "x"}]))
    before, _ = await _vector(svc, event_id)

    async with svc.begin() as conn:
        await conn.execute(text("UPDATE catalog.events SET venue_address = 'Otra 99' WHERE id = :id"), {"id": event_id})
    unchanged, _ = await _vector(svc, event_id)

    async with svc.begin() as conn:
        await conn.execute(text("UPDATE catalog.events SET title = 'IDX Jazz Fest' WHERE id = :id"), {"id": event_id})
        await conn.execute(
            text("UPDATE catalog.events SET participants = CAST(:p AS jsonb) WHERE id = :id"),
            {"id": event_id, "p": json.dumps([{"name": "Banda Dos", "role": "x"}])},
        )
    after, participants = await _vector(svc, event_id)

    assert unchanged == before
    assert "'jazz'" in after and "'rock'" not in after
    assert participants == "banda dos"


@pytest.mark.asyncio
async def test_una_palabra_en_el_titulo_pesa_mas_que_la_misma_en_la_descripcion(migrated, admin, svc):
    en_titulo = await _insert(svc, title="IDX Jazz", description="otra cosa")
    en_descripcion = await _insert(svc, title="IDX Otra cosa", description="jazz")

    async with svc.connect() as conn:
        rank = {
            str(r[0]): r[1]
            for r in await conn.execute(
                text(
                    "SELECT id, ts_rank_cd('{0.1, 0.2, 0.4, 1.0}', search_vector, "
                    "websearch_to_tsquery('catalog.search_es', 'jazz')) FROM catalog.events WHERE id = ANY(:ids)"
                ),
                {"ids": [en_titulo, en_descripcion]},
            )
        }

    assert rank[en_titulo] > rank[en_descripcion] > 0

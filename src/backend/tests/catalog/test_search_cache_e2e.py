"""Búsqueda cacheada de punta a punta con PostgreSQL, RabbitMQ y redis-cache reales (spec catalog-search-cache):
el evento publicado aparece y el cancelado desaparece en menos de 5 s, `updated` cambia el resultado y
`capacity_changed` conserva el HIT.

Los eventos se crean con SQL directo (sin outbox) para no competir con el relay del stack de desarrollo."""

import json
import uuid

import pytest
import pytest_asyncio
from catalog.test_cache_invalidation_e2e import bus, eventually, message, sql  # noqa: F401 - fixture `bus`
from catalog.test_catalog_postgres_integration import _migration_url, _run_alembic
from catalog.test_catalog_read_cache_pg import cached_app  # noqa: F401 - fixture
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def published():
    """Fábrica de eventos PUBLISHED con una sección; limpia lo creado con el rol administrador."""
    assert _run_alembic("upgrade", "head").returncode == 0
    created: list[str] = []

    async def create(category: str, title: str = "SRCHE2E base", status: str = "PUBLISHED") -> str:
        event_id = str(uuid.uuid4())
        created.append(event_id)
        await sql(
            "INSERT INTO catalog.events (id, owner_id, title, description, category, status, starts_at, ends_at, "
            "venue_name, venue_address, venue_city, participants, created_at, updated_at) "
            "VALUES (:id, gen_random_uuid(), :title, '', :category, :status, now() + interval '10 days', "
            "now() + interval '11 days', 'Estadio', 'Av 1', 'La Plata', CAST(:participants AS jsonb), now(), now())",
            id=event_id, title=title, category=category, status=status, participants=json.dumps([]),
        )
        await sql(
            "INSERT INTO catalog.inventory_sections (id, event_id, name, section_type, price_cents, currency, "
            "capacity, max_per_order, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :id, 'General', 'GENERAL', 25000, 'ARS', 100, 4, now(), now())",
            id=event_id,
        )
        return event_id

    yield create
    admin = create_async_engine(_migration_url())
    async with admin.begin() as conn:
        await conn.execute(text("DELETE FROM catalog.inventory_sections WHERE event_id = ANY(CAST(:ids AS uuid[]))"), {"ids": created})
        await conn.execute(text("DELETE FROM catalog.events WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": created})
    await admin.dispose()


def _category() -> str:
    return f"cat-{uuid.uuid4().hex[:8]}"


async def _search(client, **params):
    return await client.get("/events/search", params=params)


@pytest.mark.asyncio
async def test_un_evento_publicado_aparece_en_la_busqueda_en_menos_de_5_segundos(cached_app, bus, published):  # noqa: F811
    category = _category()
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        before = [await _search(client, category=category) for _ in range(2)]
        assert [r.headers["X-Cache"] for r in before] == ["MISS", "HIT"] and before[0].json()["total"] == 0

        event_id = await published(category)
        await bus["publish"](message("catalog.event.published.v1", event_id))

        async def visible():
            response = await _search(client, category=category)
            return response if response.json()["total"] == 1 else None

        response, elapsed = await eventually(visible)

    assert response.json()["items"][0]["id"] == event_id
    assert response.json()["items"][0]["price_from_cents"] == 25000 and elapsed < 5


@pytest.mark.asyncio
async def test_un_evento_cancelado_deja_de_aparecer_en_menos_de_5_segundos(cached_app, bus, published):  # noqa: F811
    category = _category()
    event_id = await published(category)
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        first = await _search(client, category=category)
        assert first.json()["total"] == 1 and (await _search(client, category=category)).headers["X-Cache"] == "HIT"

        await sql("UPDATE catalog.events SET status = 'CANCELLED', cancelled_at = now() WHERE id = :id", id=event_id)
        await bus["publish"](message("catalog.event.cancelled.v1", event_id))

        async def hidden():
            return (await _search(client, category=category)).json()["total"] == 0

        _, elapsed = await eventually(hidden)

    assert elapsed < 5


@pytest.mark.asyncio
async def test_updated_cambia_el_resultado_del_texto(cached_app, bus, published):  # noqa: F811
    category = _category()
    event_id = await published(category, title="SRCHE2E Rock Fest")
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        assert (await _search(client, category=category, q="reggae")).json()["total"] == 0
        assert (await _search(client, category=category, q="rock")).json()["total"] == 1

        await sql("UPDATE catalog.events SET title = 'SRCHE2E Reggae Fest' WHERE id = :id", id=event_id)
        await bus["publish"](message("catalog.event.updated.v1", event_id))

        async def renamed():
            found = (await _search(client, category=category, q="reggae")).json()["total"] == 1
            gone = (await _search(client, category=category, q="rock")).json()["total"] == 0
            return found and gone

        _, elapsed = await eventually(renamed)

    assert elapsed < 5


@pytest.mark.asyncio
async def test_capacity_changed_no_invalida_las_busquedas(cached_app, bus, published):  # noqa: F811
    category = _category()
    event_id = await published(category)
    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        await _search(client, category=category)
        assert (await _search(client, category=category)).headers["X-Cache"] == "HIT"
        assert (await client.get(f"/events/{event_id}")).status_code == 200  # detalle cacheado

        await bus["publish"](message("catalog.section.capacity_changed.v1", event_id))

        async def processed():  # capacity_changed sí borra el detalle: así se sabe que el mensaje ya se aplicó
            return (await client.get(f"/events/{event_id}")).headers["X-Cache"] == "MISS"

        await eventually(processed)
        assert (await _search(client, category=category)).headers["X-Cache"] == "HIT"

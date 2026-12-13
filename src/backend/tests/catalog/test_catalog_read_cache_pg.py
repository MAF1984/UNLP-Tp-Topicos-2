"""Lecturas cacheadas de Catalog con PostgreSQL y Redis reales (sesión propia de la carga, single-flight, tamaño)."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _run_alembic
from catalog_app.application.event_service import EventService
from catalog_app.application.inventory_service import InventoryService
from catalog_app.domain.entities import Actor, Role, RowSpec, SectionType, VenueData
from catalog_app.infrastructure.api.dependencies import ReadServices, get_cache_settings, get_read_through
from catalog_app.infrastructure.cache.config import CacheSettings
from catalog_app.infrastructure.cache.factory import build_read_through
from catalog_app.infrastructure.db.repositories import (
    PostgresAuditLogRepository,
    PostgresEventRepository,
    PostgresOutboxRepository,
    PostgresSectionRepository,
)
from catalog_app.main import create_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration


def _cache_url() -> str:
    url = os.getenv("CACHE_REDIS_URL")
    if not url:
        pytest.skip("Requiere el Redis de caché (CACHE_REDIS_URL)")
    return url


async def _publish_event(rows: int, category: str = "music") -> tuple[str, str]:
    """Crea y publica un evento con una sección NUMBERED de `rows` asientos; devuelve (event_id, section_id)."""
    assert (await asyncio.to_thread(_run_alembic, "upgrade", "head")).returncode == 0
    engine = create_async_engine(_catalog_svc_url())
    owner = Actor(user_id=uuid4(), role=Role.EVENT_OWNER)
    starts = datetime.now(UTC) + timedelta(days=10)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            repos = dict(
                event_repo=PostgresEventRepository(session), section_repo=PostgresSectionRepository(session),
                audit_log=PostgresAuditLogRepository(session), outbox=PostgresOutboxRepository(session),
            )
            events, inventory = EventService(**repos), InventoryService(**repos)
            event = await events.create_event(
                actor=owner, title=f"Cache PG {uuid4().hex[:6]}", description="d", category=category,
                starts_at=starts, ends_at=starts + timedelta(hours=3),
                venue=VenueData(name="Estadio", address="Av 25", city="La Plata"),
            )
            section = await inventory.add_section(
                actor=owner, event_id=event.id, name="Platea", section_type=SectionType.NUMBERED, price_cents=15000,
                rows=[RowSpec(row_label="A", count=rows)],
            )
            await events.publish_event(actor=owner, event_id=event.id)
            await session.commit()
            return str(event.id), str(section.id)
    finally:
        await engine.dispose()


@pytest.fixture
def cached_app(monkeypatch):
    monkeypatch.setenv("CATALOG_DATABASE_URL", _catalog_svc_url())
    from catalog_app.infrastructure.db import session as db_session

    monkeypatch.setattr(db_session, "_engine", None)
    monkeypatch.setattr(db_session, "_session_factory", None)
    # plazo holgado: estos tests miden el single-flight y la forma de la respuesta, no la latencia de Redis
    settings = CacheSettings.from_env(
        {"CACHE_ENABLED": "true", "CACHE_REDIS_URL": _cache_url(), "CACHE_OP_TIMEOUT_MS": "1000"}
    )
    read_through = build_read_through(settings)
    app = create_app()
    app.dependency_overrides[get_read_through] = lambda: read_through
    app.dependency_overrides[get_cache_settings] = lambda: settings
    return app


@pytest.mark.asyncio
async def test_detalle_y_grilla_reales_miss_y_hit_con_el_mismo_cuerpo(cached_app):
    category = f"cat-{uuid4().hex[:8]}"  # filtro único: la clave del listado no se comparte entre corridas
    event_id, section_id = await _publish_event(rows=5, category=category)

    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        detail = [await client.get(f"/events/{event_id}") for _ in range(2)]
        seats = [await client.get(f"/events/{event_id}/sections/{section_id}/seats") for _ in range(2)]
        listing = [await client.get(f"/events?category={category}") for _ in range(2)]

    assert [r.headers["X-Cache"] for r in detail] == ["MISS", "HIT"] and detail[0].json() == detail[1].json()
    assert [r.headers["X-Cache"] for r in seats] == ["MISS", "HIT"] and len(seats[0].json()) == 5
    assert [r.headers["X-Cache"] for r in listing] == ["MISS", "HIT"] and listing[0].json()["total"] == 1
    assert detail[0].json()["status"] == "PUBLISHED" and detail[0].json()["venue"]["city"] == "La Plata"


@pytest.mark.asyncio
async def test_mil_lecturas_simultaneas_de_una_clave_vencida_ejecutan_una_sola_carga(cached_app, monkeypatch):
    event_id, _ = await _publish_event(rows=3)
    opened = []
    original = ReadServices.open

    def counting_open(self):
        opened.append(1)
        return original(self)

    monkeypatch.setattr(ReadServices, "open", counting_open)

    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        responses = await asyncio.gather(*[client.get(f"/events/{event_id}") for _ in range(1000)])

    assert {r.status_code for r in responses} == {200} and len({r.text for r in responses}) == 1
    assert len(opened) == 1  # una sola consulta a PostgreSQL para las 1.000 solicitudes


@pytest.mark.asyncio
async def test_una_grilla_de_5000_asientos_se_sirve_desde_la_cache(cached_app):
    event_id, section_id = await _publish_event(rows=5000)

    async with AsyncClient(transport=ASGITransport(app=cached_app), base_url="http://catalog") as client:
        first = await client.get(f"/events/{event_id}/sections/{section_id}/seats")
        second = await client.get(f"/events/{event_id}/sections/{section_id}/seats")

    assert (first.headers["X-Cache"], second.headers["X-Cache"]) == ("MISS", "HIT")
    assert len(second.json()) == 5000 and first.text == second.text

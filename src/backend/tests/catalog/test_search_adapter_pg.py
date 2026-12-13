"""PostgresEventSearch contra PostgreSQL real: texto con relevancia, typos, filtros, orden y paginación."""

import json
import random
import string
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from catalog.test_catalog_postgres_integration import _catalog_svc_url, _migration_url, _run_alembic
from catalog_app.application.search import SearchCriteria, SearchSort
from catalog_app.infrastructure.db.search import PostgresEventSearch
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
_EVENT = text(
    "INSERT INTO catalog.events (id, owner_id, title, description, category, status, starts_at, ends_at, "
    "venue_name, venue_address, venue_city, participants, created_at, updated_at) "
    "VALUES (:id, :owner, :title, :description, :category, :status, :starts, :ends, 'Estadio', 'Av 1', :city, "
    "CAST(:participants AS jsonb), now(), now())"
)
_SECTION = text(
    "INSERT INTO catalog.inventory_sections (id, event_id, name, section_type, price_cents, currency, capacity, "
    "max_per_order, created_at, updated_at) "
    "VALUES (:id, :event, :name, 'GENERAL', :price, 'ARS', 100, 4, now(), now())"
)


def _word() -> str:
    return "".join(random.choice(string.ascii_lowercase) for _ in range(9))


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    res = _run_alembic("upgrade", "head")
    assert res.returncode == 0, res.stderr


@pytest_asyncio.fixture
async def world():
    """Una ciudad única por test aísla los datos de la base compartida con el stack de desarrollo."""
    engine = create_async_engine(_catalog_svc_url())
    yield _World(engine, city=_word())
    await engine.dispose()
    admin = create_async_engine(_migration_url())
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "DELETE FROM catalog.inventory_sections WHERE event_id IN "
                "(SELECT id FROM catalog.events WHERE title LIKE 'SRCH %')"
            )
        )
        await conn.execute(text("DELETE FROM catalog.events WHERE title LIKE 'SRCH %'"))
    await admin.dispose()


class _World:
    def __init__(self, engine, city: str) -> None:
        self.engine = engine
        self.city = city

    async def event(
        self,
        title: str,
        *,
        description: str = "",
        category: str = "music",
        status: str = "PUBLISHED",
        days: int = 10,
        ends_in_days: int | None = None,
        participants: list[str] | None = None,
        owner: UUID | None = None,
        prices: tuple[int, ...] = (10000,),
        city: str | None = None,
    ) -> UUID:
        event_id = uuid4()
        starts = NOW + timedelta(days=days)
        ends = NOW + timedelta(days=ends_in_days) if ends_in_days is not None else starts + timedelta(hours=3)
        async with self.engine.begin() as conn:
            await conn.execute(
                _EVENT,
                dict(
                    id=event_id, owner=owner or uuid4(), title=f"SRCH {title}", description=description,
                    category=category, status=status, starts=starts, ends=ends, city=city or self.city,
                    participants=json.dumps([{"name": n, "role": "banda"} for n in participants or []]),
                ),
            )
            for i, price in enumerate(prices):
                await conn.execute(_SECTION, dict(id=uuid4(), event=event_id, name=f"S{i}", price=price))
        return event_id

    async def search(self, **overrides):
        criteria = SearchCriteria(
            q=None, category=None, city=self.city, starts_from=None, starts_to=None, min_price_cents=None,
            max_price_cents=None, organizer=None, participant=None, sort=SearchSort.DATE, page=1, page_size=50,
        )
        criteria = replace(criteria, **overrides)
        if criteria.q and "sort" not in overrides:
            criteria = replace(criteria, sort=SearchSort.RELEVANCE)
        async with async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)() as session:
            return await PostgresEventSearch(session).search(criteria, now=datetime.now(UTC))

    async def ids(self, **overrides) -> list[UUID]:
        return [hit.event.id for hit in (await self.search(**overrides)).items]


@pytest.mark.asyncio
async def test_una_coincidencia_en_el_titulo_rankea_sobre_una_en_la_descripcion(world):
    en_descripcion = await world.event("Otra cosa", description="una noche de jazz")
    en_titulo = await world.event("Jazz en vivo", description="otra cosa")

    result = await world.search(q="jazz")

    assert [h.event.id for h in result.items] == [en_titulo, en_descripcion]
    assert result.items[0].score > result.items[1].score > 0


@pytest.mark.asyncio
async def test_acentos_y_plurales(world):
    event_id = await world.event("Festival de Música")

    assert await world.ids(q="musica") == [event_id]
    assert await world.ids(q="festivales") == [event_id]
    assert await world.ids(q="MÚSICA") == [event_id]


@pytest.mark.asyncio
async def test_busca_por_participante_y_por_sede(world):
    con_banda = await world.event("Gran noche", participants=["Los Rockeros"])

    assert await world.ids(q="rockeros") == [con_banda]
    assert await world.ids(q="estadio") == [con_banda]


@pytest.mark.asyncio
async def test_un_typo_de_una_letra_encuentra_el_evento_y_va_despues_de_las_coincidencias_exactas(world):
    aproximado = await world.event("Festival de Jazz", days=5)
    exacto = await world.event("Festival de Jaz", days=20)

    assert await world.ids(q="Festival de Jaz".lower()) == [exacto, aproximado]


@pytest.mark.asyncio
async def test_un_texto_sin_relacion_no_devuelve_nada(world):
    await world.event("Festival de Jazz")
    await world.event("Obra de teatro", category="theater")

    result = await world.search(q="xqzvkw")

    assert result.items == [] and result.total == 0


@pytest.mark.asyncio
async def test_solo_devuelve_publicados_y_vigentes(world):
    visible = await world.event("Rock visible")
    await world.event("Rock borrador", status="DRAFT")
    await world.event("Rock cancelado", status="CANCELLED")
    await world.event("Rock finalizado", days=-3, ends_in_days=-2)

    result = await world.search(q="rock")

    assert [h.event.id for h in result.items] == [visible] and result.total == 1


@pytest.mark.asyncio
async def test_filtra_por_categoria_y_ciudad_sin_distinguir_mayusculas(world):
    musica = await world.event("Uno", category="MUSIC", days=10)
    teatro = await world.event("Dos", category="THEATER", days=11, city=world.city.upper())
    otra_ciudad = await world.event("Tres", category="MUSIC", days=12, city=f"{world.city}x")

    assert await world.ids(category="music") == [musica]
    assert await world.ids() == [musica, teatro]  # la ciudad guardada en mayúsculas coincide
    assert await world.ids(city=f"{world.city}x") == [otra_ciudad]


@pytest.mark.asyncio
async def test_filtra_por_rango_de_fechas_inclusivo(world):
    await world.event("Temprano", days=10)
    medio = await world.event("Medio", days=20)
    await world.event("Tarde", days=40)

    got = await world.ids(starts_from=NOW + timedelta(days=15), starts_to=NOW + timedelta(days=30))

    assert got == [medio]


@pytest.mark.asyncio
async def test_filtra_por_rango_de_precios_si_alguna_seccion_lo_cumple(world):
    dos_secciones = await world.event("Dos secciones", prices=(50000, 200000))
    await world.event("Una cara", prices=(300000,))

    assert await world.ids(min_price_cents=40000, max_price_cents=100000) == [dos_secciones]
    assert await world.ids(min_price_cents=250000) != [dos_secciones]
    assert await world.ids(max_price_cents=10) == []


@pytest.mark.asyncio
async def test_filtra_por_organizador_y_participante(world):
    organizer = uuid4()
    propio = await world.event("Propio", owner=organizer, participants=["Banda Uno"])
    await world.event("Ajeno", participants=["Banda Dos"])

    assert await world.ids(organizer=organizer) == [propio]
    assert await world.ids(participant="banda uno") == [propio]
    assert await world.ids(participant="uno") == [propio]  # contiene
    assert await world.ids(participant="inexistente") == []


@pytest.mark.asyncio
async def test_el_participante_no_interpreta_comodines_de_like(world):
    await world.event("Con banda", participants=["Banda Uno"])

    assert await world.ids(participant="%") == []
    assert await world.ids(participant="_") == []


@pytest.mark.asyncio
async def test_texto_y_filtros_se_combinan_con_and(world):
    la_plata = await world.event("Festival de la ciudad")
    await world.event("Festival lejano", city=f"{world.city}x")

    assert await world.ids(q="festival") == [la_plata]


@pytest.mark.asyncio
async def test_sort_date_ordena_por_fecha_aunque_haya_texto(world):
    tercero = await world.event("Show C", days=30)
    primero = await world.event("Show A", days=10)
    segundo = await world.event("Show B", days=20)

    assert await world.ids(q="show", sort=SearchSort.DATE) == [primero, segundo, tercero]


@pytest.mark.asyncio
async def test_pagina_con_total_y_precio_desde(world):
    for i in range(25):
        await world.event(f"Evento {i:02d}", days=10 + i, prices=(90000, 15000))

    page2 = await world.search(page=2, page_size=20)
    beyond = await world.search(page=3, page_size=20)

    assert len(page2.items) == 5 and page2.total == 25
    assert {h.price_from_cents for h in page2.items} == {15000}
    assert beyond.items == [] and beyond.total == 25
    assert all(h.score is None for h in page2.items)

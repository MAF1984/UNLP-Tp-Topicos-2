"""GET /events/search: contrato HTTP, mapeo de parámetros a criterios y validación (422 VALIDATION_ERROR)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from catalog.fakes import InMemoryReadServices
from catalog.test_catalog_api import build_test_catalog_app
from catalog_app.application.search import (
    EventSearchService,
    SearchCriteria,
    SearchHit,
    SearchPage,
    SearchPort,
    SearchSort,
)
from catalog_app.domain.entities import Event, EventStatus, ParticipantData, VenueData
from catalog_app.infrastructure.api.dependencies import (
    get_event_service,
    get_inventory_service,
    get_read_services,
)
from httpx import ASGITransport, AsyncClient


class RecordingSearchPort(SearchPort):
    def __init__(self, hits: list[SearchHit] | None = None, total: int | None = None) -> None:
        self.hits = hits or []
        self.total = len(self.hits) if total is None else total
        self.criteria: list[SearchCriteria] = []

    async def search(self, criteria: SearchCriteria, *, now: datetime) -> SearchPage:
        self.criteria.append(criteria)
        return SearchPage(items=self.hits, total=self.total)


def _hit(title: str = "Festival de Jazz", *, price: int | None = 15000, score: float | None = 1.25) -> SearchHit:
    starts = datetime.now(UTC) + timedelta(days=10)
    event = Event(
        id=uuid4(), owner_id=uuid4(), title=title, description="d", category="music", status=EventStatus.PUBLISHED,
        starts_at=starts, ends_at=starts + timedelta(hours=3),
        venue=VenueData(name="Estadio", address="Av 1", city="La Plata"),
        participants=[ParticipantData(name="Banda Uno", role="banda")], published_at=starts,
    )
    return SearchHit(event=event, price_from_cents=price, score=score)


def build_search_app(port: RecordingSearchPort):
    app, *_ = build_test_catalog_app()
    services = InMemoryReadServices(
        app.dependency_overrides[get_event_service](),
        app.dependency_overrides[get_inventory_service](),
        search_service=EventSearchService(search_port=port),
    )
    app.dependency_overrides[get_read_services] = lambda: services
    return app


def http(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://catalog")


@pytest.mark.asyncio
async def test_la_busqueda_es_publica_y_devuelve_items_total_y_paginacion():
    hit = _hit()
    port = RecordingSearchPort([hit], total=41)

    async with http(build_search_app(port)) as client:
        response = await client.get("/events/search?q=jazz&page=2&page_size=1")

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["page"], body["page_size"]) == (41, 2, 1)
    item = body["items"][0]
    assert item["id"] == str(hit.event.id) and item["title"] == "Festival de Jazz"
    assert item["venue"]["city"] == "La Plata" and item["participants"][0]["name"] == "Banda Uno"
    assert (item["price_from_cents"], item["score"]) == (15000, 1.25)


@pytest.mark.asyncio
async def test_sin_texto_el_puntaje_es_nulo_y_sin_secciones_no_hay_precio():
    port = RecordingSearchPort([_hit(price=None, score=None)])

    async with http(build_search_app(port)) as client:
        item = (await client.get("/events/search")).json()["items"][0]

    assert item["price_from_cents"] is None and item["score"] is None


@pytest.mark.asyncio
async def test_search_no_se_interpreta_como_un_event_id():
    async with http(build_search_app(RecordingSearchPort())) as client:
        response = await client.get("/events/search")

    assert response.status_code == 200 and response.json()["items"] == []


@pytest.mark.asyncio
async def test_los_parametros_llegan_normalizados_al_puerto():
    port = RecordingSearchPort()
    organizer = uuid4()

    async with http(build_search_app(port)) as client:
        response = await client.get(
            "/events/search",
            params={
                "q": "  Festival   DE Jazz ", "category": "Music", "city": "La Plata",
                "from": "2027-03-15T00:00:00Z", "to": "2027-03-31T23:59:59Z", "min_price_cents": 40000,
                "max_price_cents": 100000, "organizer": str(organizer), "participant": "Banda Uno",
                "sort": "date", "page": 3, "page_size": 10,
            },
        )

    assert response.status_code == 200
    criteria = port.criteria[0]
    assert (criteria.q, criteria.category, criteria.city, criteria.participant) == (
        "festival de jazz", "music", "la plata", "banda uno"
    )
    assert criteria.starts_from == datetime(2027, 3, 15, tzinfo=UTC)
    assert criteria.starts_to == datetime(2027, 3, 31, 23, 59, 59, tzinfo=UTC)
    assert (criteria.min_price_cents, criteria.max_price_cents, criteria.organizer) == (40000, 100000, organizer)
    assert (criteria.sort, criteria.page, criteria.page_size) == (SearchSort.DATE, 3, 10)


@pytest.mark.asyncio
async def test_los_valores_por_defecto_son_pagina_1_de_20_con_relevancia_si_hay_texto():
    port = RecordingSearchPort()

    async with http(build_search_app(port)) as client:
        await client.get("/events/search?q=jazz")
        await client.get("/events/search")

    with_text, without_text = port.criteria
    assert (with_text.page, with_text.page_size, with_text.sort) == (1, 20, SearchSort.RELEVANCE)
    assert without_text.sort is SearchSort.DATE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "q=" + "a" * 101,
        "from=2027-05-01T00:00:00Z&to=2027-04-01T00:00:00Z",
        "min_price_cents=200&max_price_cents=100",
        "min_price_cents=-1",
        "max_price_cents=-5",
        "page=0",
        "page_size=0",
        "page_size=101",
        "sort=precio",
        "organizer=no-es-un-uuid",
        "from=ayer",
    ],
)
async def test_parametros_invalidos_responden_422_validation_error(query):
    port = RecordingSearchPort()

    async with http(build_search_app(port)) as client:
        response = await client.get(f"/events/search?{query}")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert port.criteria == []  # nunca llega al puerto


@pytest.mark.asyncio
async def test_el_detalle_de_un_evento_no_se_ve_afectado_por_la_ruta_de_busqueda():
    async with http(build_search_app(RecordingSearchPort())) as client:
        response = await client.get(f"/events/{uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EVENT_NOT_FOUND"

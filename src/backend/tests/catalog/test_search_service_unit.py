"""EventSearchService: normalización y validación de la búsqueda, con un fake de SearchPort."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from catalog_app.application.search import (
    MAX_QUERY_LENGTH,
    EventSearchService,
    SearchCriteria,
    SearchPage,
    SearchPort,
    SearchSort,
)
from catalog_app.domain.exceptions import ValidationError


class FakeSearchPort(SearchPort):
    def __init__(self) -> None:
        self.calls: list[tuple[SearchCriteria, datetime]] = []

    async def search(self, criteria: SearchCriteria, *, now: datetime) -> SearchPage:
        self.calls.append((criteria, now))
        return SearchPage(items=[], total=0)


@pytest.fixture
def port() -> FakeSearchPort:
    return FakeSearchPort()


@pytest.fixture
def service(port: FakeSearchPort) -> EventSearchService:
    return EventSearchService(search_port=port)


async def _criteria(service: EventSearchService, port: FakeSearchPort, **params) -> SearchCriteria:
    await service.search(**params)
    return port.calls[-1][0]


@pytest.mark.asyncio
async def test_normaliza_el_texto_a_minusculas_con_espacios_colapsados(service, port):
    criteria = await _criteria(service, port, q="  Festival   DE\tJazz  ")

    assert criteria.q == "festival de jazz"


@pytest.mark.asyncio
async def test_un_texto_vacio_o_en_blanco_equivale_a_no_buscar_texto(service, port):
    assert (await _criteria(service, port, q="   ")).q is None
    assert (await _criteria(service, port, q=None)).q is None


@pytest.mark.asyncio
async def test_normaliza_categoria_ciudad_y_participante(service, port):
    criteria = await _criteria(service, port, category=" Music ", city="  LA Plata ", participant=" Banda UNO ")

    assert (criteria.category, criteria.city, criteria.participant) == ("music", "la plata", "banda uno")


@pytest.mark.asyncio
async def test_acepta_hasta_100_caracteres_y_rechaza_mas(service, port):
    assert (await _criteria(service, port, q="a" * MAX_QUERY_LENGTH)).q == "a" * MAX_QUERY_LENGTH

    with pytest.raises(ValidationError):
        await service.search(q="a" * (MAX_QUERY_LENGTH + 1))


@pytest.mark.asyncio
async def test_rechaza_un_rango_de_fechas_invertido(service):
    with pytest.raises(ValidationError):
        await service.search(
            starts_from=datetime(2027, 5, 1, tzinfo=UTC), starts_to=datetime(2027, 4, 1, tzinfo=UTC)
        )


@pytest.mark.asyncio
async def test_acepta_fechas_iguales(service):
    moment = datetime(2027, 5, 1, tzinfo=UTC)

    await service.search(starts_from=moment, starts_to=moment)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("min_price", "max_price"),
    [(200, 100), (-1, None), (None, -5)],
)
async def test_rechaza_importes_invertidos_o_negativos(service, min_price, max_price):
    with pytest.raises(ValidationError):
        await service.search(min_price_cents=min_price, max_price_cents=max_price)


@pytest.mark.asyncio
@pytest.mark.parametrize(("page", "page_size"), [(0, 20), (1, 0), (1, 101), (-1, 20)])
async def test_rechaza_paginacion_fuera_de_rango(service, page, page_size):
    with pytest.raises(ValidationError):
        await service.search(page=page, page_size=page_size)


@pytest.mark.asyncio
async def test_rechaza_un_orden_desconocido(service):
    with pytest.raises(ValidationError):
        await service.search(sort="precio")


@pytest.mark.asyncio
async def test_el_orden_por_defecto_es_relevancia_con_texto_y_fecha_sin_texto(service, port):
    assert (await _criteria(service, port, q="jazz")).sort is SearchSort.RELEVANCE
    assert (await _criteria(service, port)).sort is SearchSort.DATE


@pytest.mark.asyncio
async def test_sort_date_se_respeta_con_texto_y_relevance_sin_texto_cae_a_fecha(service, port):
    assert (await _criteria(service, port, q="jazz", sort="date")).sort is SearchSort.DATE
    assert (await _criteria(service, port, sort="relevance")).sort is SearchSort.DATE
    assert (await _criteria(service, port, q="jazz", sort="relevance")).sort is SearchSort.RELEVANCE


@pytest.mark.asyncio
async def test_delega_en_el_puerto_con_los_filtros_y_la_hora_actual(service, port):
    organizer = uuid4()
    before = datetime.now(UTC)

    page = await service.search(
        q="rock", category="music", city="La Plata", organizer=organizer, min_price_cents=1000,
        max_price_cents=5000, page=2, page_size=10,
    )

    criteria, now = port.calls[0]
    assert page == SearchPage(items=[], total=0)
    assert (criteria.organizer, criteria.min_price_cents, criteria.max_price_cents) == (organizer, 1000, 5000)
    assert (criteria.page, criteria.page_size) == (2, 10)
    assert before <= now <= datetime.now(UTC)

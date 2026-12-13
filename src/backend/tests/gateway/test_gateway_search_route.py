"""GET /events/search en el Gateway (spec gateway-rbac): pública hacia Catalog y declarada antes de /events/{event_id}."""

import uuid

import pytest
from gateway.test_gateway_ticketing_routes import RecordingProxy, gateway_client, make_app
from gateway_app.infrastructure.route_table import ROUTE_TABLE
from shared.jwt_factory import TestJWTFactory


def _index(method: str, template: str) -> int:
    return next(i for i, p in enumerate(ROUTE_TABLE) if (p.method, p.template) == (method, template))


def test_la_tabla_declara_la_busqueda_publica_hacia_catalog():
    policy = ROUTE_TABLE[_index("GET", "/events/search")]

    assert policy.public is True and policy.upstream == "catalog"


def test_la_busqueda_se_declara_antes_que_el_detalle_del_evento():
    assert _index("GET", "/events/search") < _index("GET", "/events/{event_id}")
    assert _index("GET", "/events/mine") < _index("GET", "/events/{event_id}")


@pytest.mark.asyncio
async def test_un_visitante_anonimo_busca_y_el_gateway_reenvia_path_y_query_a_catalog():
    proxy = RecordingProxy(status_code=200, headers={"content-type": "application/json", "X-Cache": "HIT"})

    async with gateway_client(make_app(TestJWTFactory(), proxy)) as client:
        response = await client.get("/events/search", params={"q": "jazz", "page": 2, "city": "La Plata"})

    assert response.status_code == 200 and response.headers["x-cache"] == "HIT"
    call = proxy.calls[0]
    assert (call["upstream"], call["method"], call["path"]) == ("catalog", "GET", "/events/search")
    assert call["query"] == "q=jazz&page=2&city=La+Plata"
    assert not any(k.lower() == "authorization" for k in call["headers"])  # sin JWT: no se exige ni se inventa


@pytest.mark.asyncio
async def test_el_detalle_los_borradores_y_las_demas_rutas_de_catalog_siguen_igual():
    proxy = RecordingProxy(status_code=200)
    event_id = str(uuid.uuid4())
    factory = TestJWTFactory()

    async with gateway_client(make_app(factory, proxy)) as client:
        detail = await client.get(f"/events/{event_id}")
        mine_anonymous = await client.get("/events/mine")
        mine_owner = await client.get(
            "/events/mine", headers={"Authorization": f"Bearer {factory.mint(sub=str(uuid.uuid4()), role='event_owner')}"}
        )

    assert detail.status_code == 200 and proxy.calls[0]["path"] == f"/events/{event_id}"
    assert mine_anonymous.status_code == 401  # /events/mine sigue privada
    assert mine_owner.status_code == 200 and proxy.calls[1]["path"] == "/events/mine"

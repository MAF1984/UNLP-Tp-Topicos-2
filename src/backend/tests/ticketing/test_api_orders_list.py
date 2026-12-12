"""GET /orders (spec ticketing-orders-idempotency): listado paginado de las órdenes del cliente autenticado."""

import uuid

import pytest

from tests.ticketing.contract_orders import seed_order
from tests.ticketing.support_ticketing import USER_A, USER_B, assert_error, bearer, open_client
from ticketing_app.domain.ids import UserId
from ticketing_app.domain.order import OrderStatus


@pytest.fixture
def pg_uow(engine, clock):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return lambda: PostgresUnitOfWork(engine, clock=clock)


async def seed(pg_uow, clock, user: str, count: int, status=OrderStatus.PAID):
    orders = []
    for _ in range(count):
        orders.append(await seed_order(pg_uow, clock, user_id=UserId.parse(user), status=status))
        clock.advance(seconds=1)
    return orders


@pytest.mark.asyncio
async def test_primera_pagina_del_cliente_con_aislamiento(pg_uow, clock, make_app):
    """
    GIVEN un cliente con 25 órdenes y otro con 3
    WHEN el primero pide page=1&page_size=20
    THEN recibe 20 propias, total 25, del más reciente al más antiguo, con la forma de la vista y sin tickets
    """
    mine = await seed(pg_uow, clock, USER_A, 25)
    await seed(pg_uow, clock, USER_B, 3)

    async with open_client(make_app()) as client:
        resp = await client.get("/orders", params={"page": 1, "page_size": 20})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["total"], body["page"], body["page_size"], len(body["items"])) == (25, 1, 20, 20)
    assert [i["order_id"] for i in body["items"]] == [str(o.order_id) for o in reversed(mine)][:20]
    item = body["items"][0]
    assert set(item) == {"order_id", "hold_id", "event_id", "status", "total_minor", "currency", "created_at", "version"}
    assert (item["status"], item["total_minor"], item["currency"], item["version"]) == ("PAID", 1500, "ARS", 1)
    assert resp.headers["cache-control"] == "private, no-store"


@pytest.mark.asyncio
async def test_ultima_pagina_parcial_y_defaults(pg_uow, clock, make_app):
    await seed(pg_uow, clock, USER_A, 25)
    async with open_client(make_app()) as client:
        last = (await client.get("/orders?page=2&page_size=20")).json()
        default = (await client.get("/orders")).json()

    assert len(last["items"]) == 5 and last["total"] == 25
    assert (default["page"], default["page_size"], len(default["items"])) == (1, 20, 20)


@pytest.mark.asyncio
async def test_filtro_por_estado_y_cliente_sin_ordenes(pg_uow, clock, make_app):
    await seed(pg_uow, clock, USER_A, 2, OrderStatus.PAID)
    await seed(pg_uow, clock, USER_A, 1, OrderStatus.FAILED)
    async with open_client(make_app()) as client:
        paid = (await client.get("/orders?status=PAID")).json()
    async with open_client(make_app(), user=USER_B) as client:
        empty = (await client.get("/orders")).json()

    assert (paid["total"], len(paid["items"])) == (2, 2) and {i["status"] for i in paid["items"]} == {"PAID"}
    assert empty["items"] == [] and empty["total"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["page=0", "page_size=101", "page_size=0", "status=INEXISTENTE", "page=abc"])
async def test_parametros_invalidos_responden_422(make_app, query):
    async with open_client(make_app()) as client:
        resp = await client.get(f"/orders?{query}")
    assert_error(resp, 422, "VALIDATION_ERROR")


@pytest.mark.asyncio
async def test_sin_credenciales_401_y_rol_incorrecto_403(make_app):
    async with open_client(make_app(), user=None) as client:
        assert_error(await client.get("/orders"), 401, "UNAUTHENTICATED")
        assert_error(await client.get("/orders", headers=bearer(role="event_owner")), 403, "FORBIDDEN")


def test_los_ids_de_prueba_son_uuid():
    assert uuid.UUID(USER_A) != uuid.UUID(USER_B)

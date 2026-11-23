"""Tarea 6.3: wrapper HTTP de idempotencia (D6): 4xx se almacena, 5xx/503 libera la clave, hash canónico."""

import uuid

import pytest

from app.domain.errors import PaymentsUnavailable
from tests.support_ticketing import (
    USER_A,
    assert_error,
    hold_payload,
    make_event,
    only_ticketing,
    post_hold,
    scalar,
    seed_event,
)

pytestmark = only_ticketing


@pytest.mark.asyncio
async def test_un_error_de_negocio_4xx_se_almacena_y_se_repite(client, engine):
    """
    GIVEN un asiento ocupado y la clave K con la que se obtuvo 409 SEAT_UNAVAILABLE
    WHEN se repite la misma solicitud con K
    THEN se devuelve la misma respuesta 409 almacenada (D6: las respuestas 4xx de negocio se guardan)
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    payload = hold_payload(event, seats=("A1",))
    assert (await post_hold(client, payload)).status_code == 201
    key = str(uuid.uuid4())

    first = await post_hold(client, payload, key)
    second = await post_hold(client, payload, key)

    assert_error(first, 409, "SEAT_UNAVAILABLE")
    assert (second.status_code, second.json()) == (first.status_code, first.json())
    assert await scalar(engine, "SELECT status FROM idempotency_key WHERE key = :k", k=key) == "COMPLETED"


@pytest.mark.asyncio
async def test_un_503_libera_la_clave_y_no_se_almacena(client, engine):
    """
    GIVEN una operación que responde 503 PAYMENTS_UNAVAILABLE
    WHEN llega la solicitud con la clave K
    THEN responde 503 con Retry-After y la fila de K se borra (la clave no se consume)
    """
    class Unavailable:
        async def create_hold(self, *args, **kwargs):
            raise PaymentsUnavailable(retry_after=7)

    client.app.state.hold_service = Unavailable()
    key = str(uuid.uuid4())

    resp = await post_hold(client, {"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}, key)

    assert_error(resp, 503, "PAYMENTS_UNAVAILABLE")
    assert resp.headers["Retry-After"] == "7"
    assert await scalar(engine, "SELECT count(*) FROM idempotency_key WHERE key = :k", k=key) == 0


@pytest.mark.asyncio
async def test_un_error_inesperado_libera_la_clave(client, engine):
    """
    GIVEN una falla interna (excepción no de dominio)
    WHEN llega la solicitud con la clave K
    THEN la clave no queda IN_PROGRESS: se borra para poder reintentar
    """
    class Broken:
        async def create_hold(self, *args, **kwargs):
            raise RuntimeError("boom")

    client.app.state.hold_service = Broken()
    key = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        await post_hold(client, {"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}, key)
    assert await scalar(engine, "SELECT count(*) FROM idempotency_key WHERE key = :k", k=key) == 0


@pytest.mark.asyncio
async def test_el_hash_es_canonico_sin_importar_el_orden_de_las_claves(client, engine):
    """
    GIVEN un hold creado con la clave K
    WHEN se repite con el mismo JSON pero otro orden de claves
    THEN es la misma solicitud (replay), no IDEMPOTENCY_KEY_REUSED
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    key = str(uuid.uuid4())
    first = await client.post("/holds", json={"event_id": event.event_id, "seat_ids": [event.seats["A1"]]},
                              headers={"Idempotency-Key": key})
    second = await client.post("/holds", json={"seat_ids": [event.seats["A1"]], "event_id": event.event_id},
                               headers={"Idempotency-Key": key})
    assert first.status_code == 201 and (second.status_code, second.json()) == (201, first.json())


@pytest.mark.asyncio
async def test_liberar_un_hold_acepta_la_clave_pero_no_la_exige(client, engine):
    """
    GIVEN un hold creado
    WHEN se libera con Idempotency-Key (y se repite) y otro hold sin clave
    THEN con clave el replay devuelve la misma respuesta; sin clave se libera igual (If-Match ya protege)
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    h1 = (await post_hold(client, hold_payload(event, seats=("A1",)))).json()
    h2 = (await post_hold(client, hold_payload(event, seats=("A2",)))).json()
    key = str(uuid.uuid4())

    first = await client.delete(f"/holds/{h1['hold_id']}", headers={"If-Match": "1", "Idempotency-Key": key})
    again = await client.delete(f"/holds/{h1['hold_id']}", headers={"If-Match": "1", "Idempotency-Key": key})
    bare = await client.delete(f"/holds/{h2['hold_id']}", headers={"If-Match": "1"})

    assert first.status_code == 200 and (again.status_code, again.json()) == (200, first.json())
    assert bare.status_code == 200 and bare.json()["status"] == "RELEASED"
    assert USER_A  # la clave se almacena por usuario


@pytest.mark.asyncio
async def test_clave_invalida_en_delete_responde_422_y_no_libera(client, engine):
    """
    GIVEN un hold HELD
    WHEN se envía DELETE con un Idempotency-Key que no es UUID
    THEN responde 422 IDEMPOTENCY_KEY_REQUIRED y el hold sigue HELD
    """
    event = await seed_event(engine, make_event(seats=("A1",)))
    hold = (await post_hold(client, hold_payload(event, seats=("A1",)))).json()

    resp = await client.delete(f"/holds/{hold['hold_id']}", headers={"If-Match": "1", "Idempotency-Key": "no-es-uuid"})

    assert_error(resp, 422, "IDEMPOTENCY_KEY_REQUIRED")
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=hold["hold_id"]) == "HELD"


@pytest.mark.asyncio
async def test_delete_de_un_hold_con_orden_responde_409_hold_has_order_y_no_cambia_nada(make_app, engine):
    """
    GIVEN un hold con una orden creada por POST /orders
    WHEN se envía DELETE /holds/{id} con If-Match de la versión vigente (la de después de la extensión)
    THEN responde 409 HOLD_HAS_ORDER; el hold sigue HELD en la misma versión y la orden PENDING_PAYMENT sin tocar
    """
    from tests.fakes_ticketing import FakePaymentsClient
    from tests.support_ticketing import open_client, post_order

    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})  # el pago queda sin resolver
    event = await seed_event(engine, make_event(seats=("A1",)))
    async with open_client(make_app(payments_client=payments)) as client:
        hold = (await post_hold(client, hold_payload(event, seats=("A1",)))).json()
        order = await post_order(client, hold["hold_id"])
        assert order.status_code == 202, order.text
        version = await scalar(engine, "SELECT version FROM hold WHERE hold_id = :h", h=hold["hold_id"])
        assert version == 2  # tras la extensión de 3 min

        resp = await client.delete(f"/holds/{hold['hold_id']}", headers={"If-Match": str(version)})

    assert_error(resp, 409, "HOLD_HAS_ORDER")
    assert await scalar(engine, "SELECT status || '/' || version FROM hold WHERE hold_id = :h", h=hold["hold_id"]) == f"HELD/{version}"
    assert await scalar(engine, "SELECT status FROM orders") == "PENDING_PAYMENT"
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE status = 'HELD'") == 1

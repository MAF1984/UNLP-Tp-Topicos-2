"""Tareas 8.6, 8.7 y 8.9 (HTTP): POST/GET /payments y POST /webhooks/gateway sobre PostgreSQL."""

import asyncio
import uuid
from collections import Counter

import pytest

from tests.support_payments import SECRET, assert_error, only_payments, payment_body, post_payment, scalar_sql, webhook

pytestmark = only_payments


@pytest.fixture
def make_client(make_app, clock):
    from httpx import ASGITransport, AsyncClient

    from app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    clients = []

    def build(**gateway_kwargs):
        gateway = MockPaymentGateway(secret=SECRET, clock=clock, **gateway_kwargs)  # mismo reloj que la app
        app = make_app(gateway=gateway, webhook_secret=SECRET, gateway_timeout_s=0.1)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        client.app, client.gateway = app, gateway
        clients.append(client)
        return client

    yield build


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("behavior", "status", "payment_status", "event"),
    [("success", 201, "SUCCEEDED", "payments.payment.succeeded.v1"), ("reject", 201, "FAILED", "payments.payment.failed.v1"),
     ("late_confirmation", 201, "PENDING", None), ("timeout", 202, "UNKNOWN", None)],
)
async def test_post_payments_segun_el_comportamiento_de_la_pasarela(make_client, engine, behavior, status, payment_status, event):
    """
    GIVEN el mock en {behavior}
    WHEN Ticketing envía POST /payments
    THEN responde {status} con el pago en {payment_status}; solo éxito y rechazo escriben un evento en el Outbox,
         en la misma transacción que el cambio de estado
    """
    client = make_client(behavior=behavior, late_delay_s=3600)
    body = payment_body()

    resp = await post_payment(client, body)

    assert resp.status_code == status, resp.text
    data = resp.json()
    assert (data["status"], data["order_id"], data["amount_minor"], data["currency"]) == (
        payment_status, body["order_id"], 4600, "ARS")
    assert resp.headers["x-request-id"]
    types = [row async for row in _outbox_types(engine)]
    assert types == ([event] if event else [])


async def _outbox_types(engine):
    from sqlalchemy import text

    async with engine.connect() as conn:
        for row in (await conn.execute(text("SELECT type FROM outbox ORDER BY seq"))).scalars():
            yield row


@pytest.mark.asyncio
async def test_repetir_la_clave_responde_200_y_la_misma_clave_con_otro_payload_422(make_client):
    """
    GIVEN un pago creado con la clave K
    WHEN se repite igual, y luego K con otro importe
    THEN responde 200 con el mismo payment_id (un solo cobro) y 422 IDEMPOTENCY_KEY_REUSED
    """
    client = make_client()
    body, key = payment_body(), str(uuid.uuid4())
    first = await post_payment(client, body, key)
    again = await post_payment(client, body, key)
    reused = await post_payment(client, {**body, "amount_minor": 9999}, key)

    assert first.status_code == 201 and (again.status_code, again.json()["payment_id"]) == (200, first.json()["payment_id"])
    assert client.gateway.charge_count(key) == 1
    assert_error(reused, 422, "IDEMPOTENCY_KEY_REUSED")


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_diez_solicitudes_en_paralelo_con_la_misma_clave_cobran_una_sola_vez(make_client, engine):
    """
    GIVEN la misma clave y payload
    WHEN llegan 10 POST /payments en paralelo
    THEN la pasarela registra 1 solo cobro, hay 1 pago y 1 evento; las respuestas son 201 (una) y 200 (el resto)
    """
    client = make_client()
    body, key = payment_body(), str(uuid.uuid4())
    responses = await asyncio.gather(*[post_payment(client, body, key) for _ in range(10)])
    assert Counter(r.status_code for r in responses) == {201: 1, 200: 9}
    assert len({r.json()["payment_id"] for r in responses}) == 1
    assert client.gateway.charge_count(key) == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM payment") == 1
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox") == 1


@pytest.mark.asyncio
async def test_validaciones_del_request(make_client):
    """
    GIVEN solicitudes inválidas
    WHEN se envían
    THEN falta o clave no UUID -> 422 IDEMPOTENCY_KEY_REQUIRED; cuerpo inválido, importe 0 o campos de tarjeta -> 422 VALIDATION_ERROR
    """
    client = make_client()
    assert_error(await client.post("/payments", json=payment_body()), 422, "IDEMPOTENCY_KEY_REQUIRED")
    assert_error(await client.post("/payments", json=payment_body(), headers={"Idempotency-Key": "no-uuid"}), 422,
                 "IDEMPOTENCY_KEY_REQUIRED")
    for bad in ({"amount_minor": 100}, payment_body(amount_minor=0), payment_body(currency="peso"),
                {**payment_body(), "card_number": "4111111111111111", "cvv": "123"}):
        assert_error(await post_payment(client, bad), 422, "VALIDATION_ERROR")


@pytest.mark.asyncio
async def test_get_payment_200_y_404(make_client):
    """GIVEN un pago creado WHEN se consulta por id y por un id inexistente THEN 200 con el pago o 404 PAYMENT_NOT_FOUND"""
    client = make_client()
    created = (await post_payment(client, payment_body())).json()
    found = await client.get(f"/payments/{created['payment_id']}")
    assert found.status_code == 200 and found.json() == created
    assert_error(await client.get(f"/payments/{uuid.uuid4()}"), 404, "PAYMENT_NOT_FOUND")


@pytest.mark.asyncio
@pytest.mark.adr_criteria
async def test_webhook_firma_valida_confirma_y_repetido_5_veces_cambia_una_vez(make_client, engine, clock):
    """
    GIVEN un pago PENDING (late_confirmation) y un webhook payment.succeeded firmado
    WHEN la misma confirmación llega 5 veces
    THEN todas responden 200, el pago queda SUCCEEDED con un solo evento en el Outbox
    """
    client = make_client(behavior="late_confirmation", late_delay_s=3600)
    key = str(uuid.uuid4())
    created = (await post_payment(client, payment_body(), key)).json()
    body, headers = webhook(clock, "evt-1", key)

    responses = [await client.post("/webhooks/gateway", content=body, headers=headers) for _ in range(5)]

    assert [r.status_code for r in responses] == [200] * 5
    assert (await client.get(f"/payments/{created['payment_id']}")).json()["status"] == "SUCCEEDED"
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.payment.succeeded.v1'") == 1


@pytest.mark.asyncio
async def test_webhook_con_firma_invalida_o_fuera_de_ventana_responde_401_sin_efecto(make_client, engine, clock):
    """
    GIVEN un pago PENDING
    WHEN llega un webhook con firma de otro secreto, o con una marca de tiempo de hace 10 minutos
    THEN responde 401 INVALID_SIGNATURE y el pago sigue PENDING sin eventos
    """
    from datetime import timedelta

    client = make_client(behavior="late_confirmation", late_delay_s=3600)
    key = str(uuid.uuid4())
    created = (await post_payment(client, payment_body(), key)).json()
    for kwargs in ({"secret": "otro"}, {"timestamp": clock.now() - timedelta(minutes=10)}):
        body, headers = webhook(clock, f"evt-{len(kwargs)}", key, **kwargs)
        assert_error(await client.post("/webhooks/gateway", content=body, headers=headers), 401, "INVALID_SIGNATURE")
    assert (await client.get(f"/payments/{created['payment_id']}")).json()["status"] == "PENDING"
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox") == 0 and await scalar_sql(engine, "SELECT count(*) FROM webhook_event") == 0


@pytest.mark.asyncio
async def test_la_confirmacion_tardia_del_mock_llega_por_el_webhook_de_punta_a_punta(make_client, engine):
    """
    GIVEN el mock en late_confirmation (0,05 s) conectado a la app
    WHEN se crea el pago y pasa la demora
    THEN el pago pasa de PENDING a SUCCEEDED y se publica un solo payments.payment.succeeded.v1
    """
    client = make_client(behavior="late_confirmation", late_delay_s=0.05)
    created = (await post_payment(client, payment_body())).json()
    assert created["status"] == "PENDING"
    for _ in range(60):
        if (await client.get(f"/payments/{created['payment_id']}")).json()["status"] == "SUCCEEDED":
            break
        await asyncio.sleep(0.05)
    assert (await client.get(f"/payments/{created['payment_id']}")).json()["status"] == "SUCCEEDED"
    assert await scalar_sql(engine, "SELECT count(*) FROM outbox WHERE type = 'payments.payment.succeeded.v1'") == 1

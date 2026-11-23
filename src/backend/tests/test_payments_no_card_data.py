"""Tarea 8.11: ni el esquema ni los logs de Payments contienen PAN ni CVV (spec payments-gateway, D11)."""

import logging
import re

import pytest
from sqlalchemy import text

from tests.support_payments import SECRET, assert_error, only_payments, payment_body, post_payment

pytestmark = only_payments

PAN, CVV = "4111111111111111", "737"
CARD_COLUMN = re.compile(r"(pan|cvv|cvc|card|tarjeta)", re.IGNORECASE)


@pytest.mark.asyncio
async def test_ninguna_tabla_tiene_columnas_de_tarjeta(engine):
    """
    GIVEN el esquema payments migrado
    WHEN se listan todas sus columnas
    THEN ninguna se llama pan, cvv, cvc, card ni tarjeta
    """
    async with engine.connect() as conn:
        columns = (await conn.execute(
            text("SELECT table_name || '.' || column_name FROM information_schema.columns WHERE table_schema = 'payments'")
        )).scalars().all()
    assert columns and [c for c in columns if CARD_COLUMN.search(c.split(".")[1])] == []


@pytest.mark.asyncio
async def test_un_pan_o_cvv_enviado_se_rechaza_y_no_llega_a_la_base_ni_a_los_logs(make_app, engine, caplog):
    """
    GIVEN un cliente que intenta mandar número de tarjeta y CVV
    WHEN corre un flujo completo (pago, consulta, webhook inválido) con captura de logs
    THEN la solicitud con tarjeta se rechaza con VALIDATION_ERROR y ni las tablas ni los logs contienen el PAN ni el CVV
    """
    from httpx import ASGITransport, AsyncClient

    from app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    app = make_app(gateway=MockPaymentGateway(secret=SECRET), webhook_secret=SECRET, gateway_timeout_s=0.1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with caplog.at_level(logging.DEBUG):
            assert_error(await post_payment(client, {**payment_body(), "card_number": PAN, "cvv": CVV}), 422, "VALIDATION_ERROR")
            ok = await post_payment(client, payment_body())
            await client.get(f"/payments/{ok.json()['payment_id']}")
            await client.post("/webhooks/gateway", content=b'{"card":"%s"}' % PAN.encode(), headers={"X-Signature": "x", "X-Timestamp": "t"})

    assert PAN not in caplog.text and f'"{CVV}"' not in caplog.text
    async with engine.connect() as conn:
        for table in ("payment", "refund", "webhook_event", "outbox", "inbox"):
            rows = (await conn.execute(text(f"SELECT t::text FROM {table} t"))).scalars().all()
            assert not any(PAN in row for row in rows), table

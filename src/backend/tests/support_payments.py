"""Soporte de los tests de Payments: firma de webhooks, atajos HTTP y SQL de verificación.

Nada que todavía no exista se importa al nivel del módulo (el rojo debe ser un FAILED legible en el test).
"""

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient

only_payments = pytest.mark.skipif(
    os.getenv("SERVICE_NAME") != "payments", reason="Tests del servicio Payments (SERVICE_NAME=payments)"
)

SECRET = "test-webhook-secret"


def sign(timestamp: str, body: bytes, secret: str = SECRET) -> str:
    """Firma HMAC-SHA256 hexadecimal de `<timestamp>.<cuerpo>`, independiente de la implementación."""
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def webhook(clock, event_id: str, payment_ref: str, kind: str = "payment.succeeded", *, secret: str = SECRET,
            timestamp: datetime | None = None) -> tuple[bytes, dict]:
    """Cuerpo y headers de un webhook de la pasarela, firmado con el secreto compartido."""
    body = json.dumps({"event_id": event_id, "type": kind, "payment_ref": payment_ref}).encode()
    ts = (timestamp or clock.now()).isoformat()
    return body, {"X-Signature": sign(ts, body, secret), "X-Timestamp": ts, "Content-Type": "application/json"}


def payment_body(order_id: str | None = None, amount_minor: int = 4600, currency: str = "ARS") -> dict:
    return {"order_id": order_id or str(uuid.uuid4()), "amount_minor": amount_minor, "currency": currency}


async def post_payment(client, body: dict, key: str | None = None):
    return await client.post("/payments", json=body, headers={"Idempotency-Key": key or str(uuid.uuid4())})


def assert_error(resp, status: int, code: str) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = None
    assert isinstance(body, dict) and body.get("code") == code, (
        f"se esperaba {code} ({status}); respuesta: {resp.status_code} {resp.text[:200]}"
    )
    assert resp.status_code == status


async def open_client(app):
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    client.app = app
    return client


async def scalar_sql(engine, sql: str, **params):
    from sqlalchemy import text

    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)

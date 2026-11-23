"""Tarea 9.3: PaymentsHttpClient (httpx dedicado, bulkhead de 50, timeout de 6 s) verificado con httpx.MockTransport."""

import asyncio
import json
import uuid

import httpx
import pytest

from app.domain.errors import PaymentsCallFailed, PaymentsRejected
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

ORDER = str(uuid.uuid4())


def make(handler, **kwargs):
    from app.infrastructure.adapters.payments_http_client import PaymentsHttpClient

    return PaymentsHttpClient("http://payments:8000", transport=httpx.MockTransport(handler), **kwargs)


async def pay(client, order_id=ORDER):
    return await client.create_payment(order_id=order_id, amount_minor=4600, currency="ARS")


def json_response(status, body):
    return httpx.Response(status, json=body)


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "payment_status"), [(201, "SUCCEEDED"), (202, "UNKNOWN"), (200, "SUCCEEDED"), (201, "PENDING")])
async def test_2xx_incluido_202_unknown_es_exito_y_devuelve_el_pago(status, payment_status):
    """
    GIVEN Payments que responde {status} con el pago en {payment_status}
    WHEN se crea el pago
    THEN devuelve {payment_id, status} sin lanzar (un 202 UNKNOWN no es un fallo)
    """
    client = make(lambda request: json_response(status, {"payment_id": "p-1", "status": payment_status, "x": 1}))
    assert await pay(client) == {"payment_id": "p-1", "status": payment_status}


@pytest.mark.asyncio
async def test_envia_la_idempotency_key_igual_al_order_id_el_request_id_y_el_cuerpo():
    """
    GIVEN un X-Request-ID del request en curso
    WHEN se crea el pago de la orden O
    THEN hace POST /payments con Idempotency-Key = O, ese X-Request-ID y {order_id, amount_minor, currency}
    """
    from app.infrastructure.tracing import trace_id_var

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(method=request.method, url=str(request.url), headers=dict(request.headers), body=json.loads(request.content))
        return json_response(201, {"payment_id": "p", "status": "SUCCEEDED"})

    token = trace_id_var.set("req-42")
    try:
        await pay(make(handler))
    finally:
        trace_id_var.reset(token)

    assert (seen["method"], seen["url"]) == ("POST", "http://payments:8000/payments")
    assert seen["headers"]["idempotency-key"] == ORDER and seen["headers"]["x-request-id"] == "req-42"
    assert seen["body"] == {"order_id": ORDER, "amount_minor": 4600, "currency": "ARS"}


@pytest.mark.asyncio
async def test_sin_request_id_en_curso_genera_uno():
    """GIVEN una llamada de fondo sin request WHEN se crea el pago THEN igual envía un X-Request-ID (UUID)"""
    seen = {}

    def handler(request):
        seen["id"] = request.headers["x-request-id"]
        return json_response(201, {"payment_id": "p", "status": "SUCCEEDED"})

    await pay(make(handler))
    assert uuid.UUID(seen["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 404, 409, 422])
async def test_4xx_es_un_rechazo_del_cliente_y_no_un_fallo_de_payments(status):
    """
    GIVEN Payments que responde {status} con un código de error
    WHEN se crea el pago
    THEN lanza PaymentsRejected con el estado y el código (no PaymentsCallFailed: no cuenta para el breaker)
    """
    client = make(lambda request: json_response(status, {"code": "IDEMPOTENCY_KEY_REUSED", "message": "x", "request_id": "r"}))
    with pytest.raises(PaymentsRejected) as excinfo:
        await pay(client)
    assert (excinfo.value.status, excinfo.value.upstream_code) == (status, "IDEMPOTENCY_KEY_REUSED")
    assert not isinstance(excinfo.value, PaymentsCallFailed)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
async def test_5xx_y_los_4xx_transitorios_son_fallos(status):
    """GIVEN Payments que responde {status} (5xx, 408 o 429: transitorios) WHEN se crea el pago THEN lanza PaymentsCallFailed"""
    with pytest.raises(PaymentsCallFailed):
        await pay(make(lambda request: httpx.Response(status, text="boom")))


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ReadTimeout("t"), httpx.ConnectTimeout("t"), httpx.ConnectError("c"),
                                   httpx.RemoteProtocolError("p"), httpx.PoolTimeout("p")])
async def test_timeout_y_errores_de_conexion_son_fallos(error):
    """GIVEN un timeout o un error de conexión de httpx WHEN se crea el pago THEN lanza PaymentsCallFailed"""
    def handler(request):
        raise error

    with pytest.raises(PaymentsCallFailed):
        await pay(make(handler))


@pytest.mark.asyncio
async def test_una_respuesta_2xx_ilegible_es_un_fallo():
    """GIVEN un 201 cuyo cuerpo no es el contrato esperado WHEN se crea el pago THEN PaymentsCallFailed (no se asume éxito)"""
    with pytest.raises(PaymentsCallFailed):
        await pay(make(lambda request: httpx.Response(201, text="no es json")))


def test_la_configuracion_por_defecto_es_la_de_d8():
    """GIVEN el cliente sin parámetros WHEN se inspecciona THEN timeout de 6 s y límite de 50 conexiones"""
    client = make(lambda request: httpx.Response(201, json={}))
    assert (client.timeout_s, client.max_connections) == (6.0, 50)


@pytest.mark.asyncio
async def test_el_bulkhead_limita_a_50_llamadas_concurrentes():
    """
    GIVEN un Payments lento y 120 compras simultáneas
    WHEN el cliente las envía
    THEN nunca hay más de 50 llamadas en vuelo (semáforo equivalente al límite de conexiones) y todas terminan
    """
    state = {"now": 0, "max": 0}

    async def handler(request):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.02)
        state["now"] -= 1
        return json_response(201, {"payment_id": "p", "status": "SUCCEEDED"})

    client = make(handler)
    results = await asyncio.gather(*[pay(client, str(uuid.uuid4())) for _ in range(120)])
    assert len(results) == 120 and state["max"] <= 50

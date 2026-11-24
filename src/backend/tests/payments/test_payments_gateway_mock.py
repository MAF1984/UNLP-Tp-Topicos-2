"""Tareas 8.1 y 8.4: MockPaymentGateway configurable (success, reject, timeout, late_confirmation) y su libro de cobros."""

import asyncio
import json

import pytest

from payments_app.application.ports import GatewayStatus
from tests.payments.support_payments import SECRET


def make(**kwargs):
    from payments_app.infrastructure.adapters.mock_payment_gateway import MockPaymentGateway

    return MockPaymentGateway(secret=SECRET, **kwargs)


async def charge(gateway, key="k1", amount=1000):
    return await gateway.charge(idempotency_key=key, amount_minor=amount, currency="ARS")


@pytest.mark.asyncio
async def test_success_aprueba_y_registra_un_cobro():
    """
    GIVEN el mock en modo success
    WHEN se cobra con la clave K
    THEN devuelve SUCCEEDED con gateway_ref, el libro registra 1 cobro y lookup(K) coincide
    """
    gateway = make(behavior="success")
    result = await charge(gateway)
    assert result.status == GatewayStatus.SUCCEEDED and result.gateway_ref
    assert gateway.charge_count("k1") == 1
    assert (await gateway.lookup("k1")) == result
    assert await gateway.lookup("desconocida") is None


@pytest.mark.asyncio
async def test_reject_rechaza_sin_gateway_ref():
    """
    GIVEN el mock en modo reject
    WHEN se cobra
    THEN devuelve FAILED y lookup devuelve FAILED
    """
    gateway = make(behavior="reject")
    assert (await charge(gateway)).status == GatewayStatus.FAILED
    assert (await gateway.lookup("k1")).status == GatewayStatus.FAILED


@pytest.mark.asyncio
@pytest.mark.parametrize(("resolves_to", "expected"), [("succeeded", GatewayStatus.SUCCEEDED), ("failed", GatewayStatus.FAILED)])
async def test_timeout_no_responde_pero_el_cobro_queda_registrado(resolves_to, expected):
    """
    GIVEN el mock en modo timeout que resuelve a {resolves_to}
    WHEN el cobro excede el plazo del llamador
    THEN el llamador recibe TimeoutError, pero el libro tiene 1 cobro y lookup informa el resultado real
    """
    gateway = make(behavior="timeout", timeout_resolves_to=resolves_to)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(charge(gateway), timeout=0.05)
    assert gateway.charge_count("k1") == 1
    assert (await gateway.lookup("k1")).status == expected


@pytest.mark.asyncio
async def test_late_confirmation_responde_pending_y_confirma_firmado_despues():
    """
    GIVEN el mock en modo late_confirmation con 0,05 s de demora y un destino de webhook
    WHEN se cobra
    THEN responde PENDING y, pasada la demora, entrega un webhook firmado payment.succeeded con la clave como referencia
    """
    from payments_app.application.webhook_signature import verify

    delivered = []

    async def sink(raw: bytes, signature: str, timestamp: str):
        delivered.append((raw, signature, timestamp))

    gateway = make(behavior="late_confirmation", late_delay_s=0.05)
    gateway.webhook_sink = sink
    assert (await charge(gateway)).status == GatewayStatus.PENDING
    assert delivered == [] and (await gateway.lookup("k1")).status == GatewayStatus.PENDING

    await asyncio.sleep(0.2)
    raw, signature, timestamp = delivered[0]
    assert verify(SECRET, timestamp, raw, signature)
    event = json.loads(raw)
    assert (event["type"], event["payment_ref"]) == ("payment.succeeded", "k1") and event["event_id"]
    assert (await gateway.lookup("k1")).status == GatewayStatus.SUCCEEDED
    assert len(delivered) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("behavior", ["success", "reject"])
async def test_dos_cobros_con_la_misma_clave_registran_uno_solo(behavior):
    """
    GIVEN un cobro ya hecho con la clave K
    WHEN se cobra otra vez con la misma clave
    THEN devuelve el mismo resultado y el libro sigue con 1 cobro (idempotencia de la pasarela)
    """
    gateway = make(behavior=behavior)
    first, second = await charge(gateway), await charge(gateway)
    assert first == second and gateway.charge_count("k1") == 1


@pytest.mark.asyncio
async def test_el_reembolso_es_idempotente_por_refund_id():
    """
    GIVEN un cobro exitoso
    WHEN se reembolsa dos veces con el mismo refund_id
    THEN ambos responden éxito y el libro registra un solo reembolso
    """
    gateway = make(behavior="success")
    await charge(gateway)
    first = await gateway.refund(refund_id="r1", idempotency_key="k1", amount_minor=1000)
    second = await gateway.refund(refund_id="r1", idempotency_key="k1", amount_minor=1000)
    assert first.success and second.success and gateway.refund_count("r1") == 1


def test_la_configuracion_sale_de_las_variables_de_entorno(monkeypatch):
    """
    GIVEN MOCK_GATEWAY_BEHAVIOR, MOCK_TIMEOUT_RESOLVES_TO, GATEWAY_TIMEOUT_S y MOCK_LATE_DELAY_S
    WHEN se lee la configuración
    THEN se aplican los valores; sin variables rigen los defaults (success, succeeded, 5 s, 2 s); un modo inválido falla
    """
    from payments_app.infrastructure.settings import GatewaySettings

    for name in ("MOCK_GATEWAY_BEHAVIOR", "MOCK_TIMEOUT_RESOLVES_TO", "GATEWAY_TIMEOUT_S", "MOCK_LATE_DELAY_S"):
        monkeypatch.delenv(name, raising=False)
    default = GatewaySettings.from_env()
    assert (default.behavior, default.timeout_resolves_to, default.timeout_s, default.late_delay_s) == ("success", "succeeded", 5.0, 2.0)

    monkeypatch.setenv("MOCK_GATEWAY_BEHAVIOR", "timeout")
    monkeypatch.setenv("MOCK_TIMEOUT_RESOLVES_TO", "failed")
    monkeypatch.setenv("GATEWAY_TIMEOUT_S", "0.5")
    monkeypatch.setenv("MOCK_LATE_DELAY_S", "7")
    configured = GatewaySettings.from_env()
    assert (configured.behavior, configured.timeout_resolves_to, configured.timeout_s, configured.late_delay_s) == ("timeout", "failed", 0.5, 7.0)

    monkeypatch.setenv("MOCK_GATEWAY_BEHAVIOR", "caos")
    with pytest.raises(ValueError):
        GatewaySettings.from_env()

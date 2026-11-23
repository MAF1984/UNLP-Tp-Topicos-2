"""Tarea 9.4: parámetros del breaker y del cliente de Payments por variables de entorno (valores de D8)."""

import pytest

from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

VARIABLES = ("PAYMENTS_BASE_URL", "PAYMENTS_CALL_TIMEOUT_S", "PAYMENTS_MAX_CONNECTIONS", "BREAKER_FAILURE_RATE",
             "BREAKER_WINDOW_SIZE", "BREAKER_MIN_CALLS", "BREAKER_OPEN_SECONDS", "BREAKER_HALF_OPEN_PERMITS",
             "BREAKER_PERMIT_TTL_S")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_sin_variables_rigen_los_valores_de_d8():
    """
    GIVEN un entorno sin variables del breaker
    WHEN se leen los ajustes
    THEN rigen los valores de D8: 6 s, 50 conexiones, 50 %, ventana 20, mínimo 10, 30 s abierto y 3 permisos
    """
    from app.infrastructure.payments_settings import PaymentsClientSettings

    s = PaymentsClientSettings.from_env()
    assert (s.base_url, s.call_timeout_s, s.max_connections) == ("http://payments:8000", 6.0, 50)
    b = s.breaker
    assert (b.failure_rate_threshold, b.window_size, b.min_calls, b.open_seconds, b.half_open_permits) == (0.5, 20, 10, 30.0, 3)


def test_las_variables_de_entorno_sobrescriben_cada_parametro(monkeypatch):
    """GIVEN todas las variables definidas WHEN se leen los ajustes THEN cada parámetro toma su valor"""
    from app.infrastructure.payments_settings import PaymentsClientSettings

    for name, value in {"PAYMENTS_BASE_URL": "http://pagos:9000", "PAYMENTS_CALL_TIMEOUT_S": "2.5",
                        "PAYMENTS_MAX_CONNECTIONS": "10", "BREAKER_FAILURE_RATE": "0.6", "BREAKER_WINDOW_SIZE": "40",
                        "BREAKER_MIN_CALLS": "20", "BREAKER_OPEN_SECONDS": "5", "BREAKER_HALF_OPEN_PERMITS": "2",
                        "BREAKER_PERMIT_TTL_S": "7"}.items():
        monkeypatch.setenv(name, value)
    s = PaymentsClientSettings.from_env()
    assert (s.base_url, s.call_timeout_s, s.max_connections) == ("http://pagos:9000", 2.5, 10)
    b = s.breaker
    assert (b.failure_rate_threshold, b.window_size, b.min_calls, b.open_seconds) == (0.6, 40, 20, 5.0)
    assert (b.half_open_permits, b.permit_ttl_seconds) == (2, 7.0)


@pytest.mark.parametrize(("name", "value"), [("BREAKER_FAILURE_RATE", "2"), ("BREAKER_WINDOW_SIZE", "5"),
                                             ("BREAKER_HALF_OPEN_PERMITS", "0"), ("PAYMENTS_MAX_CONNECTIONS", "0"),
                                             ("BREAKER_OPEN_SECONDS", "abc")])
def test_los_valores_invalidos_fallan_al_arrancar(monkeypatch, name, value):
    """GIVEN {name}={value} WHEN se leen los ajustes THEN falla con ValueError (no se arranca mal configurado)"""
    from app.infrastructure.payments_settings import PaymentsClientSettings

    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        PaymentsClientSettings.from_env()


@pytest.mark.asyncio
async def test_la_app_arma_el_cliente_http_decorado_con_el_breaker_si_no_se_inyecta_otro(make_app, monkeypatch):
    """
    GIVEN una app sin PaymentsClient inyectado y variables del breaker definidas
    WHEN se crea
    THEN app.state.payments_client es el decorador del breaker sobre el cliente HTTP, con esa configuración
    """
    from app.infrastructure.adapters.circuit_breaker import CircuitBreakerPaymentsClient
    from app.infrastructure.adapters.payments_http_client import PaymentsHttpClient

    monkeypatch.setenv("BREAKER_OPEN_SECONDS", "12")
    monkeypatch.setenv("PAYMENTS_BASE_URL", "http://pagos:9000")
    app = make_app()
    client = app.state.payments_client
    assert isinstance(client, CircuitBreakerPaymentsClient) and isinstance(client.inner, PaymentsHttpClient)
    assert client.breaker.config.open_seconds == 12.0 and client.inner.base_url == "http://pagos:9000"

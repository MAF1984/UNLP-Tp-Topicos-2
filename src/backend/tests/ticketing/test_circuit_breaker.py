"""Tarea 9.1: Circuit Breaker hacia Payments (D8) con FakeClock: apertura, 30 s abierto, semiabierto con 3 permisos."""

import pytest

from ticketing_app.domain.errors import PaymentsCallFailed, PaymentsRejected, PaymentsUnavailable


def make(clock, **overrides):
    from ticketing_app.infrastructure.adapters.circuit_breaker import BreakerConfig, CircuitBreaker

    return CircuitBreaker(BreakerConfig(**overrides), clock)


def feed(breaker, outcomes: str) -> None:
    """Registra llamadas completas: 'S' éxito, 'F' falla (tal como las vería el decorador en estado CLOSED)."""
    for outcome in outcomes:
        breaker.begin_call()
        breaker.record(outcome == "S")


def state(breaker) -> str:
    return breaker.state.value


def test_nace_cerrado_y_con_los_valores_de_d8():
    """
    GIVEN un breaker con la configuración por defecto
    WHEN se lee su configuración y su estado
    THEN es CLOSED con ventana 20, mínimo 10 llamadas, 50 %, 30 s abierto y 3 permisos de prueba
    """
    from ticketing_app.infrastructure.adapters.circuit_breaker import BreakerConfig

    config = BreakerConfig()
    assert (config.window_size, config.min_calls, config.failure_rate_threshold) == (20, 10, 0.5)
    assert (config.open_seconds, config.half_open_permits) == (30.0, 3)


def test_no_abre_antes_del_minimo_de_10_llamadas(clock):
    """GIVEN 9 llamadas fallidas (100 %) WHEN se evalúa THEN sigue CLOSED; la 10.ª falla lo abre"""
    breaker = make(clock)
    feed(breaker, "F" * 9)
    assert state(breaker) == "CLOSED"
    feed(breaker, "F")
    assert state(breaker) == "OPEN"


@pytest.mark.parametrize(("outcomes", "expected"), [("SSSSSFFFFF", "OPEN"), ("FFFFFSSSSS", "OPEN"), ("SSSSSSFFFF", "CLOSED")])
def test_abre_con_tasa_de_fallos_de_50_por_ciento_o_mas(clock, outcomes, expected):
    """
    GIVEN 10 llamadas con {outcomes}
    WHEN se evalúa la tasa de fallos
    THEN con 50 % o más abre y con 40 % sigue cerrado
    """
    breaker = make(clock)
    feed(breaker, outcomes)
    assert state(breaker) == expected


def test_la_ventana_es_deslizante_de_20_llamadas(clock):
    """
    GIVEN 20 éxitos y luego fallos
    WHEN llegan 9 fallos y después el décimo
    THEN con 9 (11 éxitos y 9 fallos en la ventana: 45 %) sigue cerrado y con 10 (50 %) abre
    """
    breaker = make(clock)
    feed(breaker, "S" * 20 + "F" * 9)
    assert state(breaker) == "CLOSED"
    feed(breaker, "F")
    assert state(breaker) == "OPEN"


def test_abierto_rechaza_con_retry_after_decreciente_durante_30_segundos(clock):
    """
    GIVEN un breaker recién abierto
    WHEN se consulta antes de llamar, avanzando el reloj
    THEN responde PaymentsUnavailable con retry_after 30, luego 20 y 1 (mínimo 1) hasta cumplir los 30 s
    """
    breaker = make(clock)
    feed(breaker, "F" * 10)
    with pytest.raises(PaymentsUnavailable) as first:
        breaker.check()
    assert first.value.retry_after == 30
    clock.advance(seconds=10)
    with pytest.raises(PaymentsUnavailable) as second:
        breaker.check()
    assert second.value.retry_after == 20
    clock.advance(seconds=19.5)
    with pytest.raises(PaymentsUnavailable) as last:
        breaker.check()
    assert last.value.retry_after == 1
    with pytest.raises(PaymentsUnavailable):
        breaker.begin_call()  # también falla cerrado sin consulta previa


def test_a_los_30_segundos_pasa_a_semiabierto_con_3_permisos_de_prueba(clock):
    """
    GIVEN un breaker abierto
    WHEN pasan 30 s y se consulta 4 veces seguidas
    THEN queda HALF_OPEN, las 3 primeras consultas reservan un permiso y la 4.ª se rechaza
    """
    breaker = make(clock)
    feed(breaker, "F" * 10)
    clock.advance(seconds=30)
    assert state(breaker) == "HALF_OPEN"
    for _ in range(3):
        breaker.check()
    with pytest.raises(PaymentsUnavailable) as excinfo:
        breaker.check()
    assert excinfo.value.retry_after >= 1


def test_cierra_si_las_3_llamadas_de_prueba_tienen_exito(clock):
    """
    GIVEN un breaker semiabierto con 3 permisos reservados
    WHEN las 3 llamadas terminan con éxito
    THEN se cierra con la ventana limpia: 9 fallos nuevos no lo abren (mínimo de llamadas)
    """
    breaker = make(clock)
    feed(breaker, "F" * 10)
    clock.advance(seconds=30)
    for _ in range(3):
        breaker.check()
    for _ in range(3):
        breaker.begin_call()
        breaker.record(True)
    assert state(breaker) == "CLOSED"
    feed(breaker, "F" * 9)
    assert state(breaker) == "CLOSED"


def test_reabre_30_segundos_si_una_llamada_de_prueba_falla(clock):
    """
    GIVEN un breaker semiabierto con una llamada de prueba exitosa y otra que falla
    WHEN la segunda falla
    THEN vuelve a OPEN por otros 30 s completos y luego otra vez a semiabierto
    """
    breaker = make(clock)
    feed(breaker, "F" * 10)
    clock.advance(seconds=30)
    breaker.check()
    breaker.check()
    breaker.begin_call()
    breaker.record(True)
    breaker.begin_call()
    breaker.record(False)
    assert state(breaker) == "OPEN"
    with pytest.raises(PaymentsUnavailable) as excinfo:
        breaker.check()
    assert excinfo.value.retry_after == 30
    clock.advance(seconds=30)
    assert state(breaker) == "HALF_OPEN"


def test_un_permiso_reservado_y_nunca_usado_vence_y_se_devuelve(clock):
    """
    GIVEN 3 permisos reservados por consultas previas cuya llamada nunca se hizo (p. ej. el hold venció en el medio)
    WHEN pasa el tiempo de vida de la reserva
    THEN los permisos vuelven al conjunto y se pueden reservar de nuevo
    """
    breaker = make(clock, permit_ttl_seconds=15)
    feed(breaker, "F" * 10)
    clock.advance(seconds=30)
    for _ in range(3):
        breaker.check()
    with pytest.raises(PaymentsUnavailable):
        breaker.check()
    clock.advance(seconds=16)
    breaker.check()  # no lanza: las reservas vencieron


def test_cerrado_no_reserva_permisos(clock):
    """GIVEN un breaker cerrado WHEN se consulta 50 veces THEN nunca rechaza ni consume permisos"""
    breaker = make(clock)
    for _ in range(50):
        breaker.check()
    assert state(breaker) == "CLOSED"


def test_la_configuracion_invalida_se_rechaza(clock):
    """GIVEN parámetros fuera de rango WHEN se construye la configuración THEN falla con ValueError"""
    from ticketing_app.infrastructure.adapters.circuit_breaker import BreakerConfig

    for bad in ({"failure_rate_threshold": 0}, {"failure_rate_threshold": 1.5}, {"window_size": 5, "min_calls": 10},
                {"open_seconds": 0}, {"half_open_permits": 0}):
        with pytest.raises(ValueError):
            BreakerConfig(**bad)


# ---------------------------------------------------------------- decorador de PaymentsClient
class ScriptedClient:
    """PaymentsClient interno guionado: cada elemento es un resultado (dict) o una excepción a lanzar."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    async def ensure_available(self) -> None:
        return None

    async def create_payment(self, *, order_id: str, amount_minor: int, currency: str) -> dict:
        self.calls += 1
        outcome = self.script.pop(0) if self.script else {"payment_id": "p", "status": "SUCCEEDED"}
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def decorated(clock, inner):
    from ticketing_app.application.ports import PaymentsClient
    from ticketing_app.infrastructure.adapters.circuit_breaker import (
        BreakerConfig,
        CircuitBreaker,
        CircuitBreakerPaymentsClient,
    )

    breaker = CircuitBreaker(BreakerConfig(), clock)
    client = CircuitBreakerPaymentsClient(inner, breaker)
    assert isinstance(client, PaymentsClient)
    return client, breaker


async def pay(client):
    return await client.create_payment(order_id="o1", amount_minor=100, currency="ARS")


@pytest.mark.asyncio
async def test_el_decorador_cuenta_solo_timeouts_conexion_y_5xx_como_fallos(clock):
    """
    GIVEN un cliente que responde 202 UNKNOWN, 4xx (PaymentsRejected) y fallos reales (PaymentsCallFailed)
    WHEN se hacen 30 llamadas con 2xx y 4xx
    THEN el breaker sigue cerrado (no cuentan); 10 PaymentsCallFailed seguidos lo abren
    """
    inner = ScriptedClient()
    client, breaker = decorated(clock, inner)
    for i in range(30):
        inner.script.append({"payment_id": "p", "status": "UNKNOWN"} if i % 3 == 0 else
                            PaymentsRejected(status=422, upstream_code="IDEMPOTENCY_KEY_REUSED") if i % 3 == 1 else
                            {"payment_id": "p", "status": "SUCCEEDED"})
        try:
            await pay(client)
        except PaymentsRejected:
            pass
    assert breaker.state.value == "CLOSED"

    inner.script.extend(PaymentsCallFailed() for _ in range(10))
    for _ in range(10):
        with pytest.raises(PaymentsCallFailed):
            await pay(client)
    assert breaker.state.value == "OPEN"


@pytest.mark.asyncio
async def test_con_el_circuito_abierto_no_se_llama_a_payments_ni_siquiera_sin_consulta_previa(clock):
    """
    GIVEN un breaker abierto
    WHEN se intenta ensure_available y luego create_payment
    THEN ambos lanzan PaymentsUnavailable con retry_after y el cliente interno no recibe ninguna llamada (fail closed)
    """
    inner = ScriptedClient(*[PaymentsCallFailed() for _ in range(10)])
    client, _ = decorated(clock, inner)
    for _ in range(10):
        with pytest.raises(PaymentsCallFailed):
            await pay(client)
    calls = inner.calls
    for action in (client.ensure_available, lambda: pay(client)):
        with pytest.raises(PaymentsUnavailable) as excinfo:
            await action()
        assert excinfo.value.retry_after == 30
    assert inner.calls == calls


@pytest.mark.asyncio
async def test_recuperacion_consulta_reserva_permiso_la_llamada_lo_usa_y_el_circuito_se_cierra(clock):
    """
    GIVEN un circuito abierto y Payments recuperado tras 30 s
    WHEN llegan 3 compras: cada una consulta (reserva un permiso) y luego llama
    THEN las 3 llamadas de prueba tienen éxito, el circuito se cierra y la cuarta compra se acepta sin reservas
    """
    inner = ScriptedClient(*[PaymentsCallFailed() for _ in range(10)])
    client, breaker = decorated(clock, inner)
    for _ in range(10):
        with pytest.raises(PaymentsCallFailed):
            await pay(client)
    clock.advance(seconds=30)

    for _ in range(3):
        await client.ensure_available()
        assert (await pay(client))["status"] == "SUCCEEDED"
    assert breaker.state.value == "CLOSED"
    await client.ensure_available()
    assert (await pay(client))["status"] == "SUCCEEDED"


@pytest.mark.asyncio
async def test_una_excepcion_inesperada_no_cuenta_pero_libera_el_permiso(clock):
    """
    GIVEN un breaker semiabierto y un error de programación (no de red) en la llamada
    WHEN ocurre durante una llamada de prueba
    THEN no se registra como fallo ni como éxito y el permiso queda disponible
    """
    inner = ScriptedClient(*[PaymentsCallFailed() for _ in range(10)], RuntimeError("bug"))
    client, breaker = decorated(clock, inner)
    for _ in range(10):
        with pytest.raises(PaymentsCallFailed):
            await pay(client)
    clock.advance(seconds=30)
    await client.ensure_available()
    with pytest.raises(RuntimeError):
        await pay(client)
    assert breaker.state.value == "HALF_OPEN"
    for _ in range(3):
        await client.ensure_available()  # los 3 permisos siguen disponibles

"""Tarea 3.4: agregado Hold (TTL, extensión única, límites, version). El tiempo siempre viene del Clock."""

from datetime import timedelta

import pytest

from app.domain.errors import HoldAlreadyExtended, HoldExpired, InvalidTransition, LimitExceeded, StaleVersion
from app.domain.hold import Hold, HoldStatus
from app.domain.ids import HoldId, SeatId, UserId, ZoneId
from app.domain.money import Money
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def _seats(n):
    return tuple(SeatId.new() for _ in range(n))


def _prices(seat_ids, zones, seat_price=1500, zone_price=800):
    return {**{str(s): seat_price for s in seat_ids}, **{str(z): zone_price for z, _ in zones}}


def _hold(clock, seats=1, zones=()):
    seat_ids = _seats(seats)
    return Hold.create(
        HoldId.new(), UserId.new(), event_id=HoldId.new().value, seat_ids=seat_ids, zones=zones, now=clock.now(),
        unit_prices=_prices(seat_ids, zones), currency="ARS",
    )


def test_hold_nuevo_vence_a_los_10_minutos(clock):
    """
    GIVEN el Clock en t0
    WHEN se crea un hold
    THEN queda HELD, version 1, sin extensiones y con held_until = t0 + 10 min
    """
    hold = _hold(clock)
    assert hold.status == HoldStatus.HELD
    assert (hold.version, hold.extension_count) == (1, 0)
    assert hold.held_until == clock.now() + timedelta(minutes=10)


def test_el_ttl_puede_venir_del_evento(clock):
    """
    GIVEN un evento con hold_ttl_seconds = 300 (D3)
    WHEN se crea el hold con ese ttl
    THEN held_until = t0 + 5 min
    """
    seat_ids = _seats(1)
    hold = Hold.create(
        HoldId.new(), UserId.new(), event_id=HoldId.new().value, seat_ids=seat_ids, zones=(),
        now=clock.now(), ttl=timedelta(seconds=300), unit_prices=_prices(seat_ids, ()), currency="ARS",
    )
    assert hold.held_until == clock.now() + timedelta(minutes=5)


def test_vencimiento_se_evalua_contra_el_reloj(clock):
    """
    GIVEN un hold que vence en t0 + 10 min
    WHEN el Clock avanza a justo el instante, y luego 1 segundo más
    THEN en el límite todavía vale; pasado el límite está vencido (held_until < now)
    """
    hold = _hold(clock)
    clock.advance(minutes=10)
    assert not hold.is_expired(clock.now())
    clock.advance(seconds=1)
    assert hold.is_expired(clock.now())


@pytest.mark.parametrize(("seats", "ok"), [(6, True), (7, False)])
def test_limite_de_6_asientos(clock, seats, ok):
    """
    GIVEN un pedido de {seats} asientos
    WHEN se crea el hold
    THEN con 6 se acepta y con 7 falla con LimitExceeded
    """
    if ok:
        assert len(_hold(clock, seats=seats).seat_ids) == seats
    else:
        with pytest.raises(LimitExceeded):
            _hold(clock, seats=seats)


@pytest.mark.parametrize(("quantities", "ok"), [((8,), True), ((9,), False), ((5, 4), False), ((5, 3), True)])
def test_limite_de_8_entradas_de_zona_por_orden(clock, quantities, ok):
    """
    GIVEN un pedido de zonas con cantidades {quantities}
    WHEN se crea el hold
    THEN el total de entradas de zona no puede superar 8 (LimitExceeded)
    """
    zones = tuple((ZoneId.new(), q) for q in quantities)
    if ok:
        assert _hold(clock, seats=0, zones=zones).zones == zones
    else:
        with pytest.raises(LimitExceeded):
            _hold(clock, seats=0, zones=zones)


def test_hold_vacio_o_con_cantidad_invalida_es_un_error(clock):
    """
    GIVEN un hold sin asientos ni zonas, o una zona con cantidad 0
    WHEN se crea
    THEN falla con ValueError
    """
    with pytest.raises(ValueError):
        _hold(clock, seats=0)
    with pytest.raises(ValueError):
        _hold(clock, seats=0, zones=((ZoneId.new(), 0),))


def test_extension_unica_de_3_minutos(clock):
    """
    GIVEN un hold vigente sin extender
    WHEN se extiende
    THEN held_until suma 3 min, extension_count = 1 y version = 2; una segunda extensión falla
    """
    hold = _hold(clock)
    original = hold.held_until
    hold.extend(clock.now())
    assert hold.held_until == original + timedelta(minutes=3)
    assert (hold.extension_count, hold.version) == (1, 2)
    with pytest.raises(HoldAlreadyExtended):
        hold.extend(clock.now())
    assert (hold.extension_count, hold.version) == (1, 2)


def test_no_se_extiende_un_hold_vencido(clock):
    """
    GIVEN un hold vencido
    WHEN se intenta extender
    THEN falla con HoldExpired y no cambia
    """
    hold = _hold(clock)
    clock.advance(minutes=11)
    with pytest.raises(HoldExpired):
        hold.extend(clock.now())
    assert (hold.extension_count, hold.version) == (0, 1)


def test_liberar_exige_la_version_vigente(clock):
    """
    GIVEN un hold en version 1
    WHEN se libera con If-Match 2 (desactualizado) y luego con 1
    THEN la primera falla con StaleVersion sin cambios; la segunda lo deja RELEASED en version 2
    """
    hold = _hold(clock)
    with pytest.raises(StaleVersion):
        hold.release(expected_version=2)
    assert (hold.status, hold.version) == (HoldStatus.HELD, 1)
    hold.release(expected_version=1)
    assert (hold.status, hold.version) == (HoldStatus.RELEASED, 2)


def test_cada_transicion_incrementa_la_version_y_los_finales_no_se_reabren(clock):
    """
    GIVEN holds que expiran o se venden
    WHEN se aplican expire() y mark_sold()
    THEN la version sube en 1; un hold ya terminado rechaza más transiciones
    """
    expired = _hold(clock)
    expired.expire()
    assert (expired.status, expired.version) == (HoldStatus.EXPIRED, 2)
    with pytest.raises(InvalidTransition):
        expired.release(expected_version=2)
    with pytest.raises(InvalidTransition):
        expired.mark_sold()

    sold = _hold(clock)
    sold.mark_sold()
    assert (sold.status, sold.version) == (HoldStatus.SOLD, 2)


def test_un_pago_a_tiempo_puede_vender_un_hold_vencido_que_nadie_tomo(clock):
    """
    GIVEN un hold con held_until vencido pero aún HELD (nadie lo tomó; D10)
    WHEN llega el pago y se marca vendido
    THEN pasa a SOLD (la corrección no depende de la hora)
    """
    hold = _hold(clock)
    clock.advance(minutes=30)
    hold.mark_sold()
    assert hold.status == HoldStatus.SOLD


# ---------------------------------------------------------------- copia del precio (D4)
def test_el_total_se_calcula_desde_la_copia_del_precio_del_hold(clock):
    """
    GIVEN un hold de 2 asientos a 1500 y 3 entradas de zona a 800 (copia tomada al crearse)
    WHEN se calcula price()
    THEN el total es 2 x 1500 + 3 x 800 = 5400 ARS, y sigue igual tras extender o liberar
    """
    zone = ZoneId.new()
    hold = _hold(clock, seats=2, zones=((zone, 3),))
    assert hold.price() == Money(5400, "ARS")
    hold.extend(clock.now())
    assert hold.price() == Money(5400, "ARS")


def test_la_copia_de_precios_no_comparte_estado_con_quien_la_paso(clock):
    """
    GIVEN un hold creado con un diccionario de precios
    WHEN quien lo pasó modifica después su diccionario
    THEN el precio del hold no cambia (es una copia)
    """
    seat_ids = _seats(1)
    prices = _prices(seat_ids, ())
    hold = Hold.create(
        HoldId.new(), UserId.new(), event_id=HoldId.new().value, seat_ids=seat_ids, zones=(), now=clock.now(),
        unit_prices=prices, currency="ARS",
    )
    prices[str(seat_ids[0])] = 99999
    assert hold.price() == Money(1500, "ARS")


@pytest.mark.parametrize("bad", ["falta", "negativo", "moneda"])
def test_el_hold_exige_un_precio_valido_para_cada_linea(clock, bad):
    """
    GIVEN un precio faltante, negativo o una moneda inválida
    WHEN se crea el hold
    THEN falla con ValueError (no existen holds sin precio)
    """
    seat_ids = _seats(1)
    prices = _prices(seat_ids, ())
    currency = "ARS"
    if bad == "falta":
        prices = {}
    elif bad == "negativo":
        prices[str(seat_ids[0])] = -1
    else:
        currency = "peso"
    with pytest.raises(ValueError):
        Hold.create(
            HoldId.new(), UserId.new(), event_id=HoldId.new().value, seat_ids=seat_ids, zones=(), now=clock.now(),
            unit_prices=prices, currency=currency,
        )

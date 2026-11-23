"""Tarea 3.1: value objects (Identity, Money, identificadores) y errores de dominio de Ticketing."""

import uuid
from dataclasses import FrozenInstanceError

import pytest

from app.domain.errors import (
    DomainError,
    HoldAlreadyExtended,
    HoldExpired,
    InvalidTransition,
    LimitExceeded,
    SeatUnavailable,
    StaleVersion,
    ZoneSoldOut,
)
from app.domain.identity import Identity, Role
from app.domain.ids import HoldId, OrderId, SeatId, UserId, ZoneId
from app.domain.money import Money
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


# ---------------------------------------------------------------- Money
def test_money_suma_y_multiplica_en_unidades_menores():
    """
    GIVEN dos importes en ARS (centavos)
    WHEN se suman y se multiplica uno por una cantidad
    THEN el resultado es exacto, entero y en la misma moneda
    """
    assert Money(150000, "ARS") + Money(80000, "ARS") == Money(230000, "ARS")
    assert Money(80000, "ARS").times(3) == Money(240000, "ARS")


def test_money_rechaza_importes_invalidos():
    """
    GIVEN importes negativos, no enteros o con moneda inválida
    WHEN se construye Money
    THEN falla con ValueError
    """
    with pytest.raises(ValueError):
        Money(-1, "ARS")
    with pytest.raises(ValueError):
        Money(10.5, "ARS")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Money(10, "peso")


def test_money_no_suma_monedas_distintas():
    """
    GIVEN importes en ARS y USD
    WHEN se suman
    THEN falla con ValueError
    """
    with pytest.raises(ValueError):
        Money(1, "ARS") + Money(1, "USD")


def test_money_es_inmutable():
    """
    GIVEN un Money
    WHEN se intenta modificar
    THEN lanza FrozenInstanceError
    """
    with pytest.raises(FrozenInstanceError):
        Money(1, "ARS").amount_minor = 2  # type: ignore[misc]


# ---------------------------------------------------------------- identificadores
def test_ids_se_parsean_y_comparan_por_valor():
    """
    GIVEN un UUID como texto y como UUID
    WHEN se parsea a HoldId
    THEN ambos son iguales, hashables y se imprimen como el UUID
    """
    raw = str(uuid.uuid4())
    assert HoldId.parse(raw) == HoldId.parse(uuid.UUID(raw))
    assert str(HoldId.parse(raw)) == raw
    assert len({HoldId.parse(raw), HoldId.parse(raw)}) == 1


def test_ids_de_tipos_distintos_nunca_son_iguales():
    """
    GIVEN el mismo UUID envuelto en HoldId y en OrderId
    WHEN se comparan
    THEN son distintos (no se puede confundir un hold con una orden)
    """
    value = uuid.uuid4()
    assert HoldId(value) != OrderId(value)
    assert {SeatId, ZoneId, UserId, HoldId, OrderId}


def test_ids_new_genera_valores_distintos_y_parse_rechaza_basura():
    """
    GIVEN el constructor new() y un texto que no es UUID
    WHEN se generan dos ids y se parsea la basura
    THEN new() no repite y parse lanza ValueError
    """
    assert OrderId.new() != OrderId.new()
    with pytest.raises(ValueError):
        OrderId.parse("no-es-uuid")


# ---------------------------------------------------------------- Identity
def test_identity_es_inmutable_y_solo_el_cliente_compra():
    """
    GIVEN identidades con distintos roles
    WHEN se consulta can_purchase
    THEN solo CUSTOMER puede comprar (ADR 010) y la identidad no se puede mutar
    """
    user = str(uuid.uuid4())
    assert Identity(user, Role.CUSTOMER).can_purchase
    assert not Identity(user, Role.ADMIN).can_purchase
    assert not Identity(user, Role.EVENT_OWNER).can_purchase
    with pytest.raises(FrozenInstanceError):
        Identity(user).role = Role.ADMIN  # type: ignore[misc]


def test_identity_exige_user_id_uuid():
    """
    GIVEN un user_id que no es UUID
    WHEN se construye Identity
    THEN falla con ValueError
    """
    with pytest.raises(ValueError):
        Identity("juan")


# ---------------------------------------------------------------- errores
@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SeatUnavailable, "SEAT_UNAVAILABLE"),
        (ZoneSoldOut, "ZONE_SOLD_OUT"),
        (StaleVersion, "STALE_VERSION"),
        (LimitExceeded, "LIMIT_EXCEEDED"),
        (HoldExpired, "HOLD_EXPIRED"),
        (HoldAlreadyExtended, "HOLD_ALREADY_EXTENDED"),
        (InvalidTransition, "INVALID_TRANSITION"),
    ],
)
def test_errores_de_dominio_exponen_su_codigo(error, code):
    """
    GIVEN un error de dominio
    WHEN se lanza
    THEN es un DomainError con el código del contrato (D13) y un mensaje
    """
    with pytest.raises(DomainError) as excinfo:
        raise error()
    assert excinfo.value.code == code
    assert str(excinfo.value)

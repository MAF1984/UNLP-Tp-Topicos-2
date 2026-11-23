"""Tarea 3.2: máquina de estados de la asignación (spec ticketing-holds, transiciones válidas de asignación)."""

from itertools import product

import pytest

from app.domain.allocation import AllocationStatus, transition_allocation
from app.domain.errors import InvalidTransition
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing

S = AllocationStatus
VALID = {
    (S.HELD, S.SOLD),
    (S.HELD, S.EXPIRED),
    (S.HELD, S.RELEASED),
    (S.SOLD, S.RELEASED),
}


@pytest.mark.parametrize(("current", "target"), sorted(VALID, key=str))
def test_transiciones_validas_de_asignacion(current, target):
    """
    GIVEN una asignación en {current}
    WHEN se pide pasarla a {target}
    THEN la transición se acepta y devuelve el nuevo estado
    """
    assert transition_allocation(current, target) == target


@pytest.mark.parametrize(
    ("current", "target"), sorted(set(product(S, S)) - VALID, key=str)
)
def test_el_resto_de_transiciones_se_rechaza(current, target):
    """
    GIVEN una asignación en {current}
    WHEN se pide pasarla a {target} (no permitido, incluida la identidad)
    THEN falla con InvalidTransition
    """
    with pytest.raises(InvalidTransition):
        transition_allocation(current, target)


def test_expired_no_pasa_a_sold():
    """
    GIVEN una asignación EXPIRED (escenario de la spec)
    WHEN se intenta pasarla a SOLD
    THEN la operación falla
    """
    with pytest.raises(InvalidTransition):
        transition_allocation(S.EXPIRED, S.SOLD)

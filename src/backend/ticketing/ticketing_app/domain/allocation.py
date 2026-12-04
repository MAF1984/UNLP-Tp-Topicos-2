from enum import StrEnum

from ticketing_app.domain.errors import InvalidTransition


class AllocationStatus(StrEnum):
    HELD = "HELD"
    SOLD = "SOLD"
    EXPIRED = "EXPIRED"
    RELEASED = "RELEASED"


_ALLOWED = {
    AllocationStatus.HELD: {AllocationStatus.SOLD, AllocationStatus.EXPIRED, AllocationStatus.RELEASED},
    AllocationStatus.SOLD: {AllocationStatus.RELEASED},
    AllocationStatus.EXPIRED: set(),
    AllocationStatus.RELEASED: set(),
}


def transition_allocation(current: AllocationStatus, target: AllocationStatus) -> AllocationStatus:
    """HELD→SOLD|EXPIRED|RELEASED y SOLD→RELEASED; todo lo demás se rechaza."""
    if target not in _ALLOWED[current]:
        raise InvalidTransition(f"Asignación: {current} → {target} no está permitido")
    return target

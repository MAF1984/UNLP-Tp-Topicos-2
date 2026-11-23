import re
from dataclasses import dataclass

_CURRENCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Money:
    """Importe en unidades menores (centavos), siempre entero y no negativo."""

    amount_minor: int
    currency: str

    def __post_init__(self):
        if not isinstance(self.amount_minor, int) or isinstance(self.amount_minor, bool) or self.amount_minor < 0:
            raise ValueError("amount_minor debe ser un entero no negativo")
        if not isinstance(self.currency, str) or not _CURRENCY.match(self.currency):
            raise ValueError("currency debe ser un código de 3 letras mayúsculas (ISO 4217)")

    def __add__(self, other: "Money") -> "Money":
        if other.currency != self.currency:
            raise ValueError("No se pueden sumar importes de monedas distintas")
        return Money(self.amount_minor + other.amount_minor, self.currency)

    def times(self, quantity: int) -> "Money":
        return Money(self.amount_minor * quantity, self.currency)

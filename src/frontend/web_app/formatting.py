"""Formato de importes y fechas para las plantillas (sin `float`: los importes se calculan con `Decimal`)."""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

_CENTS = Decimal(100)


def format_money(cents, currency: str | None = None) -> str:
    """`1500000` y `ARS` -> `15.000,00 ARS` (miles con punto y decimales con coma)."""
    if cents is None:
        return "-"
    try:
        amount = (Decimal(str(cents)) / _CENTS).quantize(Decimal("0.01"))
    except InvalidOperation:
        return "-"
    text = f"{amount:,.2f}".replace(",", "\0").replace(".", ",").replace("\0", ".")
    return f"{text} {currency}" if currency else text


def format_utc(value) -> str:
    """Normaliza una fecha ISO 8601 a `dd/mm/aaaa HH:MM UTC`; un valor ilegible se muestra tal cual."""
    if not value:
        return "-"
    if not isinstance(value, str):
        return str(value)
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)  # sin zona se interpreta como UTC (decisión 9 del design)
    return moment.astimezone(UTC).strftime("%d/%m/%Y %H:%M UTC")

"""Conversión de los formularios del owner a los payloads del Gateway (sin `float` ni dependencias de Flask)."""

import re
from datetime import datetime

MAX_SEATS_PER_SECTION = 5000
MAX_ZONE_CAPACITY = 1_000_000

_PRICE_RE = re.compile(r"([0-9]{1,12})(?:[.,]([0-9]{1,2}))?")
_ROW_RE = re.compile(r"([A-Za-z0-9]{1,16})\s*:\s*([0-9]{1,5})")
_CAPACITY_RE = re.compile(r"[0-9]{1,7}")
_DATETIME_FORMATS = ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S")


class OwnerFormError(ValueError):
    """Dato del formulario inválido: el mensaje está en español y se muestra tal cual al usuario."""


def parse_price_cents(text: str) -> int:
    """`15000` -> 1500000; `15000,50` o `15000.5` -> 1500050. Aritmética entera: nunca pasa por `float`."""
    match = _PRICE_RE.fullmatch((text or "").strip())
    if match is None:
        raise OwnerFormError("Ingresá el precio como 15000 o 15000,50 (sin separador de miles).")
    whole, fraction = match.group(1), match.group(2) or ""
    return int(whole) * 100 + int((fraction + "0")[:2])


def parse_rows(text: str) -> list[dict]:
    """Una fila por línea con el formato `fila:cantidad` (por ejemplo `A:10`)."""
    rows: list[dict] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _ROW_RE.fullmatch(line)
        if match is None:
            raise OwnerFormError(f"Fila inválida: «{line}». Usá el formato fila:cantidad, por ejemplo A:10.")
        count = int(match.group(2))
        if not 1 <= count <= MAX_SEATS_PER_SECTION:
            raise OwnerFormError(f"La cantidad de asientos de «{line}» debe estar entre 1 y {MAX_SEATS_PER_SECTION}.")
        rows.append({"row_label": match.group(1), "count": count})
    if not rows:
        raise OwnerFormError("Ingresá al menos una fila, una por línea, con el formato fila:cantidad (ej. A:10).")
    if sum(r["count"] for r in rows) > MAX_SEATS_PER_SECTION:
        raise OwnerFormError(f"Una sección admite hasta {MAX_SEATS_PER_SECTION} asientos en total.")
    return rows


def parse_participants(text: str) -> list[dict]:
    """Un participante por línea con el formato `nombre:rol`; el rol es lo que sigue al último `:`."""
    participants: list[dict] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        name, separator, role = line.rpartition(":")
        if not separator or not name.strip() or not role.strip():
            raise OwnerFormError(f"Participante inválido: «{line}». Usá el formato nombre:rol (ej. Banda X:Músico).")
        participants.append({"name": name.strip(), "role": role.strip()})
    return participants


def parse_utc_datetime(text: str, label: str) -> str:
    """El valor de un `datetime-local` se interpreta como UTC y se envía como ISO 8601 con `Z`."""
    value = (text or "").strip()
    for fmt in _DATETIME_FORMATS:
        try:
            return f"{datetime.strptime(value, fmt):%Y-%m-%dT%H:%M:%S}Z"
        except ValueError:
            continue
    raise OwnerFormError(f"La fecha de {label} no es válida.")


def parse_capacity(text: str) -> int:
    value = (text or "").strip()
    if not _CAPACITY_RE.fullmatch(value) or not 1 <= int(value) <= MAX_ZONE_CAPACITY:
        raise OwnerFormError(f"La capacidad debe ser un número entre 1 y {MAX_ZONE_CAPACITY}.")
    return int(value)

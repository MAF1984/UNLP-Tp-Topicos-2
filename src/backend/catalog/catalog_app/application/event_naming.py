import re

# <contexto>.<entidad>.<hecho>.v<N>, p. ej. catalog.event.published.v1
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.v(\d+)$")


def event_version(event_type: str) -> int:
    """Versión del evento según el sufijo `.v<N>`; ValueError si el nombre no cumple la convención."""
    match = _EVENT_TYPE.match(event_type)
    if match is None:
        raise ValueError(f"Nombre de evento inválido: {event_type!r} (se espera <contexto>.<entidad>.<hecho>.v<N>)")
    return int(match.group(1))

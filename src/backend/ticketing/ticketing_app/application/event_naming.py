import re

# <contexto>.<entidad>.<hecho>.v<N>, p. ej. ticketing.order.paid.v1 (AGENTS.md, D9)
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.v(\d+)$")


def event_version(event_type: str) -> int:
    """Versión del evento según su nombre; ValueError si no cumple la convención de eventos versionados."""
    match = _EVENT_TYPE.match(event_type)
    if match is None:
        raise ValueError(f"Nombre de evento inválido: {event_type!r} (se espera <contexto>.<entidad>.<hecho>.v<N>)")
    return int(match.group(1))

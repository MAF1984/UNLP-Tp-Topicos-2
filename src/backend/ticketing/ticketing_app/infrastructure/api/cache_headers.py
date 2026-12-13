from fastapi import Response

from ticketing_app.application.cache_ports import CacheOutcome


def apply_x_cache(response: Response, outcome: CacheOutcome) -> None:
    """Cabecera de diagnóstico: cómo se resolvió la lectura (`HIT`, `MISS`, `STALE` o `BYPASS`)."""
    response.headers["X-Cache"] = outcome.value

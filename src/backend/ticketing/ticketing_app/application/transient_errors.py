"""Conflictos transitorios de la base (deadlock, falla de serialización): se reintentan en el momento.

El dominio y la aplicación no conocen el driver: se reconocen por el SQLSTATE que expone el error original (asyncpg lo
llama `sqlstate`; SQLAlchemy lo envuelve en `.orig` y Python lo encadena en `__cause__`).
"""

import asyncio
from collections.abc import Awaitable, Callable

TRANSIENT_SQLSTATES = {"40P01", "40001"}  # deadlock_detected y serialization_failure


def is_transient_conflict(error: BaseException | None) -> bool:
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if {getattr(error, "sqlstate", None), getattr(error, "pgcode", None)} & TRANSIENT_SQLSTATES:
            return True
        error = getattr(error, "orig", None) or error.__cause__
    return False


async def retry_on_conflict[T](operation: Callable[[], Awaitable[T]], attempts: int = 3, pause_s: float = 0.0) -> T:
    """Ejecuta `operation` (que abre su propia transacción) y la repite si PostgreSQL la abortó por un conflicto."""
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as error:
            if attempt == attempts or not is_transient_conflict(error):
                raise
            await asyncio.sleep(pause_s)
    raise AssertionError("inalcanzable")

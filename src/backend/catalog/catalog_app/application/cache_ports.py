"""Puertos y tipos de la caché de lectura (ADR 004, design D4 y D5). Sin dependencias de Redis ni de frameworks."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class CacheOutcome(StrEnum):
    """Cómo se resolvió una lectura; es el valor de la cabecera `X-Cache`."""

    HIT = "HIT"
    MISS = "MISS"
    STALE = "STALE"
    BYPASS = "BYPASS"


class CacheUnavailable(Exception):
    """La caché no respondió o está fuera de servicio: la lectura se resuelve contra PostgreSQL."""


@dataclass(frozen=True)
class CacheEntry:
    value: str
    soft_expires_at: float  # instante (epoch, en segundos) a partir del cual la entrada se considera vencida


@dataclass(frozen=True)
class Loaded:
    """Resultado de cargar un dato de la fuente. `cacheable = False`: no debe guardarse (p. ej. un borrador)."""

    value: str
    cacheable: bool = True


@dataclass(frozen=True)
class ReadResult:
    value: str
    outcome: CacheOutcome


@dataclass(frozen=True)
class Bump:
    """Incrementa un contador (generación o versión de namespace). `ttl_s` acota su vida; `None` = sin vencimiento."""

    key: str
    ttl_s: int | None = None


class CacheObserver:
    """Observador de la caché (métricas). La implementación por defecto no hace nada."""

    def read(self, cache: str, outcome: CacheOutcome) -> None:
        """Una lectura de la caché `cache` se resolvió con `outcome`."""

    def invalidated(self, cache: str, event_type: str) -> None:
        """Se invalidó la caché `cache` por un evento de dominio."""


class CachePort(ABC):
    """Caché clave-valor con vencimiento blando más ventana de gracia, contadores y escritura condicional."""

    enabled: bool = True

    @abstractmethod
    async def get(self, key: str) -> CacheEntry | None:
        """La entrada, aunque esté vencida (blando) mientras siga dentro de la gracia; `None` si no existe."""

    @abstractmethod
    async def set(
        self, key: str, value: str, *, ttl_s: float, grace_s: float, guard: tuple[str, int] | None = None
    ) -> bool:
        """Guarda con vencimiento blando `ttl_s` y conserva `grace_s` más. Con `guard = (clave, generación)` solo guarda
        si el contador sigue valiendo esa generación (escritura condicional). Devuelve si se guardó."""

    @abstractmethod
    async def counter(self, key: str) -> int:
        """Valor de un contador (0 si no existe)."""

    @abstractmethod
    async def invalidate(self, *, delete: Sequence[str] = (), bump: Sequence[Bump] = ()) -> None:
        """Borra claves e incrementa contadores de forma atómica."""

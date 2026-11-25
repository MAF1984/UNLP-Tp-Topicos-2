"""Identidad de la sesión y almacén de tokens con renovación serializada por sesión (design, decisiones 3 y 4).

Los tokens NO viven dentro del dict de la sesión de Flask: esa sesión se guarda completa al final de cada request y un
request que empezó antes de un refresh devolvería a Redis el refresh token viejo. Como el refresh token es de un solo
uso (su reutilización revoca la familia, ADR 010), los tokens tienen su propia clave, que solo escriben el login, el
refresh y el logout.
"""

import json
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import asdict, dataclass

from flask import session

from web_app.errors import ApiError
from web_app.ports import GatewayPort

REFRESH_MARGIN_S = 30


class SessionExpired(Exception):
    """El Gateway rechazó el refresh token: la sesión ya no es válida y hay que volver a iniciar sesión."""


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    access_expires_at: float


@dataclass(frozen=True)
class CurrentUser:
    email: str
    role: str


def current_sid() -> str | None:
    return getattr(session, "sid", None)


def current_user() -> CurrentUser | None:
    role = session.get("role")
    return CurrentUser(email=session.get("email", ""), role=role) if role else None


class _SidLock:
    """Lock por sesión; admite referencias débiles para que el registro no crezca sin límite."""

    __slots__ = ("lock", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.Lock()


class TokenManager:
    """Guarda los tokens por sid y renueva el access token con un lock por sesión.

    El lock es un `threading.Lock` en memoria: solo serializa hilos de un mismo proceso, por eso la web corre con un
    único worker (ver el Dockerfile). Dentro del lock se relee el almacén, así que quien espera usa el token que el
    otro hilo ya renovó en lugar de rotar el refresh token por segunda vez.
    """

    def __init__(
        self,
        redis_client,
        key_prefix: str,
        ttl_s: int,
        gateway_provider: Callable[[], GatewayPort],
        clock: Callable[[], float] = time.time,
        margin_s: int = REFRESH_MARGIN_S,
    ) -> None:
        self._redis = redis_client
        self._prefix = key_prefix
        self._ttl_s = ttl_s
        self._gateway_provider = gateway_provider
        self._clock = clock
        self._margin_s = margin_s
        self._locks: weakref.WeakValueDictionary[str, _SidLock] = weakref.WeakValueDictionary()
        self._guard = threading.Lock()
        self._local = threading.local()

    def _key(self, sid: str) -> str:
        return f"{self._prefix}{sid}"

    def store(self, sid: str, tokens: Tokens) -> None:
        self._redis.set(self._key(sid), json.dumps(asdict(tokens)), ex=self._ttl_s)

    def get(self, sid: str) -> Tokens | None:
        raw = self._redis.get(self._key(sid))
        return Tokens(**json.loads(raw)) if raw else None

    def delete(self, sid: str) -> None:
        self._redis.delete(self._key(sid))

    def _lock_for(self, sid: str) -> _SidLock:
        with self._guard:
            lock = self._locks.get(sid)
            if lock is None:
                lock = self._locks[sid] = _SidLock()
            return lock

    def _is_fresh(self, tokens: Tokens) -> bool:
        return tokens.access_expires_at - self._clock() > self._margin_s

    def access_token(self, sid: str | None) -> str | None:
        """Access token vigente de la sesión (renovándolo si hace falta) o None si no hay sesión con tokens."""
        if not sid or getattr(self._local, "refreshing", False):
            return None  # durante el refresh no se envía el token vencido
        tokens = self.get(sid)
        if tokens is None:
            return None
        if self._is_fresh(tokens):
            return tokens.access_token

        # El _SidLock debe seguir referenciado durante toda la sección crítica: el registro lo guarda con referencia
        # débil y, si se descarta, otro hilo crearía un lock distinto para la misma sesión.
        sid_lock = self._lock_for(sid)
        with sid_lock.lock:
            tokens = self.get(sid)  # relectura dentro del lock: otro hilo pudo haber renovado
            if tokens is None:
                return None
            if self._is_fresh(tokens):
                return tokens.access_token
            return self._refresh(sid, tokens)

    def _refresh(self, sid: str, tokens: Tokens) -> str:
        self._local.refreshing = True
        try:
            payload = self._gateway_provider().refresh(tokens.refresh_token)
        except ApiError as exc:
            if exc.status == 401:
                self.delete(sid)
                raise SessionExpired from exc
            raise  # fallo transitorio: la sesión se conserva
        finally:
            self._local.refreshing = False
        renewed = Tokens(
            payload["access_token"],
            payload["refresh_token"],
            self._clock() + int(payload["expires_in"]),
        )
        self.store(sid, renewed)  # se persiste antes de soltar el lock
        return renewed.access_token

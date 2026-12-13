"""Identidad de la sesión y almacén de tokens con lock distribuido en Redis (ADR 010 & ADR 015).

Los tokens NO viven dentro del dict de la sesión de Flask: esa sesión se guarda completa al final de cada request y un
request que empezó antes de un refresh devolvería a Redis el refresh token viejo. Como el refresh token es de un solo
uso (su reutilización revoca la familia, ADR 010), los tokens tienen su propia clave, que solo escriben el login, el
refresh y el logout. La renovación se serializa con un lock distribuido en Redis (`SET NX EX` + liberación atómica
`WATCH/GET/MULTI/DELETE/EXEC`) para soportar múltiples workers Gunicorn sin doble rotación.
"""

import json
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from flask import session
from redis.exceptions import WatchError

from web_app.errors import ApiError
from web_app.ports import GatewayPort

REFRESH_MARGIN_S = 30
DEFAULT_LOCK_TTL_S = 15
DEFAULT_LOCK_WAIT_S = 12.0
_LOCK_POLL_INTERVAL_S = 0.05


class SessionExpired(Exception):
    """El Gateway rechazó el refresh token: la sesión ya no es válida y hay que volver a iniciar sesión."""


class RefreshLockTimeout(Exception):
    """No se pudo adquirir el lock distribuido de renovación dentro del tiempo máximo de espera."""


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


class TokenManager:
    """Guarda los tokens por sid y renueva el access token con un lock distribuido en Redis por sesión."""

    def __init__(
        self,
        redis_client,
        key_prefix: str,
        ttl_s: int,
        gateway_provider: Callable[[], GatewayPort],
        clock: Callable[[], float] = time.time,
        margin_s: int = REFRESH_MARGIN_S,
        lock_ttl_s: int = DEFAULT_LOCK_TTL_S,
        lock_wait_s: float = DEFAULT_LOCK_WAIT_S,
    ) -> None:
        self._redis = redis_client
        self._prefix = key_prefix
        self._ttl_s = ttl_s
        self._gateway_provider = gateway_provider
        self._clock = clock
        self._margin_s = margin_s
        self.lock_ttl_s = lock_ttl_s
        self.lock_wait_s = lock_wait_s
        self._local = threading.local()

    def _key(self, sid: str) -> str:
        return f"{self._prefix}{sid}"

    def _lock_key(self, sid: str) -> str:
        return f"{self._prefix}lock:{sid}"

    def store(self, sid: str, tokens: Tokens) -> None:
        self._redis.set(self._key(sid), json.dumps(asdict(tokens)), ex=self._ttl_s)

    def get(self, sid: str) -> Tokens | None:
        raw = self._redis.get(self._key(sid))
        return Tokens(**json.loads(raw)) if raw else None

    def delete(self, sid: str) -> None:
        self._redis.delete(self._key(sid))

    def _is_fresh(self, tokens: Tokens) -> bool:
        return tokens.access_expires_at - self._clock() > self._margin_s

    def _acquire_lock(self, lock_key: str) -> str:
        owner_token = secrets.token_urlsafe(16)
        deadline = time.monotonic() + self.lock_wait_s
        while True:
            if self._redis.set(lock_key, owner_token, nx=True, ex=self.lock_ttl_s):
                return owner_token
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RefreshLockTimeout(f"Timeout esperando el lock distribuido {lock_key}")
            time.sleep(min(_LOCK_POLL_INTERVAL_S, remaining))

    def _release_lock(self, lock_key: str, owner_token: str) -> None:
        expected_bytes = owner_token.encode("utf-8")
        with self._redis.pipeline() as pipe:
            try:
                pipe.watch(lock_key)
                current = pipe.get(lock_key)
                if current in (expected_bytes, owner_token):
                    pipe.multi()
                    pipe.delete(lock_key)
                    pipe.execute()
                else:
                    pipe.unwatch()
            except WatchError:
                return

    def access_token(self, sid: str | None) -> str | None:
        """Access token vigente de la sesión (renovándolo si hace falta) o None si no hay sesión con tokens."""
        if not sid or getattr(self._local, "refreshing", False):
            return None  # durante el refresh no se envía el token vencido
        tokens = self.get(sid)
        if tokens is None:
            return None
        if self._is_fresh(tokens):
            return tokens.access_token

        lock_key = self._lock_key(sid)
        owner_token = self._acquire_lock(lock_key)
        try:
            tokens = self.get(sid)  # relectura dentro del lock: otro worker pudo haber renovado
            if tokens is None:
                return None
            if self._is_fresh(tokens):
                return tokens.access_token
            return self._refresh(sid, tokens)
        finally:
            self._release_lock(lock_key, owner_token)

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

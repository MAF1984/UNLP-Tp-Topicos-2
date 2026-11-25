"""Configuración de ByteTicket leída del entorno (los `overrides` del llamador tienen precedencia)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_GATEWAY_URL = "http://gateway:8000"
DEFAULT_SESSION_REDIS_URL = "redis://redis:6379/1"
DEFAULT_SESSION_KEY_PREFIX = "byteticket:session:"
DEFAULT_GATEWAY_TIMEOUT_S = 10.0
DEFAULT_SESSION_LIFETIME_HOURS = 8
_TRUE_VALUES = {"1", "true", "yes", "on"}


class ConfigError(RuntimeError):
    """Falta o es inválida una variable de entorno obligatoria."""


@dataclass(frozen=True)
class Settings:
    secret_key: str
    gateway_url: str
    gateway_timeout_s: float
    session_redis_url: str
    session_key_prefix: str
    session_cookie_secure: bool
    session_lifetime_hours: int

    @classmethod
    def load(
        cls,
        overrides: Mapping[str, object] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> "Settings":
        values: dict[str, object] = dict(os.environ if environ is None else environ)
        values.update(overrides or {})

        secret_key = str(values.get("WEB_SECRET_KEY") or "")
        if not secret_key:
            raise ConfigError("Falta la variable de entorno WEB_SECRET_KEY (clave de firma de la sesión).")
        try:
            timeout = float(values.get("GATEWAY_TIMEOUT_S", DEFAULT_GATEWAY_TIMEOUT_S))
        except (TypeError, ValueError) as exc:
            raise ConfigError("GATEWAY_TIMEOUT_S debe ser un número de segundos.") from exc

        return cls(
            secret_key=secret_key,
            gateway_url=str(values.get("GATEWAY_URL") or DEFAULT_GATEWAY_URL).rstrip("/"),
            gateway_timeout_s=timeout,
            session_redis_url=str(values.get("SESSION_REDIS_URL") or DEFAULT_SESSION_REDIS_URL),
            session_key_prefix=str(values.get("SESSION_KEY_PREFIX") or DEFAULT_SESSION_KEY_PREFIX),
            session_cookie_secure=str(values.get("SESSION_COOKIE_SECURE", "false")).lower() in _TRUE_VALUES,
            session_lifetime_hours=int(values.get("SESSION_LIFETIME_HOURS", DEFAULT_SESSION_LIFETIME_HOURS)),
        )

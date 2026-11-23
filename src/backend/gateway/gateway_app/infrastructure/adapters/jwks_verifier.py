import json
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import jwt

from gateway_app.application.ports import TokenVerifierPort
from gateway_app.domain.auth_models import (
    AuthenticatedUser,
    AuthUnavailableError,
    InvalidTokenError,
)


class JWKSVerifier(TokenVerifierPort):
    """
    Verificador JWT stateless ES256 con caché JWKS (10 min),
    cooldown de 30 s ante kid desconocido y stale-if-error.
    """

    def __init__(
        self,
        *,
        jwks_url: str | None = None,
        jwks_fetcher: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        issuer: str = "ticketera-identity",
        audience: str = "ticketera-api",
        cache_ttl_seconds: float = 600.0,
        unknown_kid_cooldown_seconds: float = 30.0,
        leeway_seconds: int = 30,
    ) -> None:
        base = os.getenv("IDENTITY_SERVICE_URL", "http://identity:8001").rstrip("/")
        self._jwks_url = jwks_url or f"{base}/.well-known/jwks.json"
        self._jwks_fetcher = jwks_fetcher
        self._issuer = issuer
        self._audience = audience
        self._cache_ttl = cache_ttl_seconds
        self._cooldown = unknown_kid_cooldown_seconds
        self._leeway = leeway_seconds

        self._keys: dict[str, Any] = {}
        self._last_fetch: float = 0.0
        self._last_unknown_refresh: float = 0.0

    async def _fetch_jwks(self) -> dict[str, Any]:
        if self._jwks_fetcher is not None:
            return await self._jwks_fetcher()
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(self._jwks_url)
            resp.raise_for_status()
            return resp.json()

    async def _refresh_keys(self, *, is_unknown_kid: bool = False) -> None:
        now = time.monotonic()
        if is_unknown_kid and (now - self._last_unknown_refresh) < self._cooldown:
            return
        if is_unknown_kid:
            self._last_unknown_refresh = now

        try:
            data = await self._fetch_jwks()
            parsed: dict[str, Any] = {}
            for jwk_entry in data.get("keys", []):
                kid = jwk_entry.get("kid")
                if kid:
                    parsed[kid] = jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(jwk_entry))
            if parsed:
                self._keys = parsed
                self._last_fetch = now
        except (httpx.HTTPError, ValueError, KeyError, OSError) as exc:
            # Stale-if-error: si ya había caché, seguimos operando; si está fría -> 503
            if not self._keys:
                raise AuthUnavailableError("No se pudieron obtener claves JWKS de Identity.") from exc

    async def verify(self, token: str) -> AuthenticatedUser:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise InvalidTokenError("Header JWT malformado.") from exc

        if header.get("alg") != "ES256":
            raise InvalidTokenError("Algoritmo JWT no permitido.")

        kid = header.get("kid")
        if not kid:
            raise InvalidTokenError("JWT sin kid.")

        now = time.monotonic()
        if not self._keys or (now - self._last_fetch) >= self._cache_ttl:
            await self._refresh_keys(is_unknown_kid=False)

        key = self._keys.get(kid)
        if key is None:
            await self._refresh_keys(is_unknown_kid=True)
            key = self._keys.get(kid)

        if key is None:
            raise InvalidTokenError("Clave de firma desconocida.")

        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["ES256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["sub", "role", "iss", "aud", "exp", "iat", "jti"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidTokenError("Token inválido o expirado.") from exc

        return AuthenticatedUser(user_id=str(claims["sub"]), role=str(claims["role"]))

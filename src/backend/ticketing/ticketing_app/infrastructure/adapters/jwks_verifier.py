"""Verificador local del JWT ES256 de Identity (ADR 010 rev. 3). Cada servicio tiene su copia (como catalog_app).

Valida firma, `kid`, `iss`, `aud`, `exp` y la presencia de `sub`, `role`, `iss`, `aud`, `exp`, `iat` y `jti`. El JWKS
se cachea 10 min; un `kid` desconocido lo refresca a lo sumo cada 30 s; si Identity no responde y ya hay claves en
caché se sigue con ellas (stale-if-error), y si la caché está fría se lanza AuthUnavailable (503).
"""

import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import jwt

from ticketing_app.application.ports import TokenVerifierPort
from ticketing_app.domain.errors import AuthUnavailable, Unauthenticated
from ticketing_app.domain.identity import Identity, Role

REQUIRED_CLAIMS = ["sub", "role", "iss", "aud", "exp", "iat", "jti"]


class JWKSVerifier(TokenVerifierPort):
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
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        base = os.getenv("IDENTITY_SERVICE_URL", "http://identity:8001").rstrip("/")
        self._jwks_url = jwks_url or f"{base}/.well-known/jwks.json"
        self._jwks_fetcher = jwks_fetcher
        self._issuer = issuer
        self._audience = audience
        self._cache_ttl = cache_ttl_seconds
        self._cooldown = unknown_kid_cooldown_seconds
        self._leeway = leeway_seconds
        self._monotonic = monotonic
        self._keys: dict[str, Any] = {}
        self._last_fetch = 0.0
        self._last_unknown_refresh = 0.0

    async def _fetch_jwks(self) -> dict[str, Any]:
        if self._jwks_fetcher is not None:
            return await self._jwks_fetcher()
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(self._jwks_url)
            response.raise_for_status()
            return response.json()

    async def _refresh_keys(self, *, unknown_kid: bool) -> None:
        now = self._monotonic()
        if unknown_kid:
            if now - self._last_unknown_refresh < self._cooldown:
                return
            self._last_unknown_refresh = now
        try:
            data = await self._fetch_jwks()
            parsed = {
                entry["kid"]: jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(entry))
                for entry in data.get("keys", [])
                if entry.get("kid")
            }
            if parsed:
                self._keys, self._last_fetch = parsed, now
        except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
            if not self._keys:  # sin caché no se puede validar; con caché se sigue con las claves viejas
                raise AuthUnavailable() from error

    async def verify(self, token: str) -> Identity:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise Unauthenticated() from error
        kid = header.get("kid")
        if header.get("alg") != "ES256" or not kid:
            raise Unauthenticated()

        if not self._keys or self._monotonic() - self._last_fetch >= self._cache_ttl:
            await self._refresh_keys(unknown_kid=False)
        key = self._keys.get(kid)
        if key is None:
            await self._refresh_keys(unknown_kid=True)
            key = self._keys.get(kid)
        if key is None:
            raise Unauthenticated()

        try:
            claims = jwt.decode(
                token, key, algorithms=["ES256"], audience=self._audience, issuer=self._issuer,
                leeway=self._leeway, options={"require": REQUIRED_CLAIMS},
            )
            uuid.UUID(str(claims["sub"]))
            return Identity(user_id=str(claims["sub"]), role=Role(claims["role"]))
        except (jwt.PyJWTError, ValueError) as error:  # firma, vencimiento, claims, sub no UUID o rol desconocido
            raise Unauthenticated() from error

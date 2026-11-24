import json
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import httpx
import jwt

from catalog_app.application.ports import TokenVerifierPort
from catalog_app.domain.entities import Actor, Role
from catalog_app.domain.exceptions import AuthUnavailableError, UnauthenticatedError


class CatalogJWKSVerifier(TokenVerifierPort):
    """Verificador JWT ES256 local de Catalog con caché JWKS (10 min) y cooldown (30 s)."""

    def __init__(
        self,
        *,
        jwks_fetcher: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        cache_ttl: float = 600.0,
        unknown_cooldown: float = 30.0,
    ) -> None:
        base = os.getenv("IDENTITY_SERVICE_URL", "http://identity:8001").rstrip("/")
        self._jwks_url = f"{base}/.well-known/jwks.json"
        self._fetcher = jwks_fetcher
        self._issuer = issuer or os.getenv("JWT_ISSUER", "ticketera-identity")
        self._audience = audience or os.getenv("JWT_AUDIENCE", "ticketera-api")
        self._ttl = cache_ttl
        self._cooldown = unknown_cooldown
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0
        self._unknown_at: float = 0.0

    async def _load_keys(self, *, unknown_kid: bool = False) -> None:
        now = time.monotonic()
        if unknown_kid and (now - self._unknown_at) < self._cooldown:
            return
        if unknown_kid:
            self._unknown_at = now
        try:
            if self._fetcher is not None:
                payload = await self._fetcher()
            else:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    resp = await client.get(self._jwks_url)
                    resp.raise_for_status()
                    payload = resp.json()
            keys = {
                entry["kid"]: jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(entry))
                for entry in payload.get("keys", [])
                if entry.get("kid")
            }
            if keys:
                self._keys = keys
                self._fetched_at = now
        except (httpx.HTTPError, ValueError, KeyError, OSError) as exc:
            if not self._keys:
                raise AuthUnavailableError("No se pudieron obtener claves JWKS.") from exc

    async def verify(self, token: str) -> Actor:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise UnauthenticatedError("Token malformado.") from exc

        if header.get("alg") != "ES256" or not header.get("kid"):
            raise UnauthenticatedError("Algoritmo o kid inválido.")

        kid = header["kid"]
        if not self._keys or (time.monotonic() - self._fetched_at) >= self._ttl:
            await self._load_keys(unknown_kid=False)

        key = self._keys.get(kid)
        if key is None:
            await self._load_keys(unknown_kid=True)
            key = self._keys.get(kid)
        if key is None:
            raise UnauthenticatedError("Clave de firma desconocida.")

        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["ES256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=30,
                options={"require": ["sub", "role", "iss", "aud", "exp", "iat", "jti"]},
            )
            return Actor(user_id=UUID(str(claims["sub"])), role=Role(str(claims["role"])))
        except (jwt.PyJWTError, ValueError, KeyError) as exc:
            raise UnauthenticatedError("Token inválido o expirado.") from exc

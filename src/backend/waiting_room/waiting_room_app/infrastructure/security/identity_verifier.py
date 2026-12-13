"""Verificador local del JWT ES256 de Identity con JWKS cacheado (ADR 010): sin llamar a Identity por solicitud."""

import json
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import jwt

from waiting_room_app.domain.errors import AuthUnavailable, Unauthenticated
from waiting_room_app.domain.models import Principal


class IdentityJWKSVerifier:
    def __init__(
        self,
        *,
        jwks_fetcher: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        jwks_url: str | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        cache_ttl: float = 600.0,
        unknown_cooldown: float = 30.0,
    ) -> None:
        self._fetcher = jwks_fetcher
        self._jwks_url = jwks_url or os.getenv("IDENTITY_JWKS_URL", "http://identity:8001/.well-known/jwks.json")
        self._issuer = issuer or os.getenv("JWT_ISSUER", "ticketera-identity")
        self._audience = audience or os.getenv("JWT_AUDIENCE", "ticketera-api")
        self._ttl = cache_ttl
        self._cooldown = unknown_cooldown
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0
        self._unknown_at = 0.0

    async def _load_keys(self, *, unknown_kid: bool) -> None:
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
                    response = await client.get(self._jwks_url)
                    response.raise_for_status()
                    payload = response.json()
            keys = {
                entry["kid"]: jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(entry))
                for entry in payload.get("keys", [])
                if entry.get("kid")
            }
            if keys:
                self._keys, self._fetched_at = keys, now
        except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
            if not self._keys:
                raise AuthUnavailable("No se pudieron obtener las claves de Identity.") from error

    async def verify(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise Unauthenticated("Token malformado.") from error
        if header.get("alg") != "ES256" or not header.get("kid"):
            raise Unauthenticated("Algoritmo o kid inválido.")

        if not self._keys or (time.monotonic() - self._fetched_at) >= self._ttl:
            await self._load_keys(unknown_kid=False)
        key = self._keys.get(header["kid"])
        if key is None:
            await self._load_keys(unknown_kid=True)
            key = self._keys.get(header["kid"])
        if key is None:
            raise Unauthenticated("Clave de firma desconocida.")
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
        except jwt.PyJWTError as error:
            raise Unauthenticated("Token inválido o expirado.") from error
        return Principal(user_id=str(claims["sub"]), role=str(claims["role"]))

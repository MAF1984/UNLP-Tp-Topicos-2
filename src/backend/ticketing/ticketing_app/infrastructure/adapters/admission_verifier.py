"""Verificador local del token de admisión del Waiting Room (ADR 003 rev. 3, design D5 y D6).

JWT ES256 con `iss = ticketera-waiting-room` y `aud = ticketera-admission`; liga `sub` (usuario) y `evt` (evento). Las
claves públicas se cachean 10 min. Un `kid` desconocido, o una firma inválida con un `kid` conocido (el Waiting Room
reinició con una clave efímera nueva), refrescan el JWKS a lo sumo cada 30 s. Si el Waiting Room no responde y ya hay
claves en caché se sigue con ellas; con la caché fría se lanza AdmissionUnavailable (fail closed, solo con cola).
"""

import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import jwt

from ticketing_app.application.ports import AdmissionVerifier
from ticketing_app.domain.errors import AdmissionRequired, AdmissionUnavailable

ISSUER = "ticketera-waiting-room"
AUDIENCE = "ticketera-admission"
REQUIRED_CLAIMS = ["sub", "evt", "iss", "aud", "exp", "jti"]


class JWKSAdmissionVerifier(AdmissionVerifier):
    def __init__(
        self,
        *,
        jwks_url: str | None = None,
        jwks_fetcher: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        clock: Callable[[], float] = time.time,
        cache_ttl_seconds: float = 600.0,
        unknown_kid_cooldown_seconds: float = 30.0,
        leeway_seconds: int = 30,
    ) -> None:
        self._jwks_url = jwks_url or os.getenv("WR_JWKS_URL", "http://waiting-room:8004/.well-known/jwks.json")
        self._fetcher = jwks_fetcher
        self._clock = clock
        self._ttl = cache_ttl_seconds
        self._cooldown = unknown_kid_cooldown_seconds
        self._leeway = leeway_seconds
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0
        self._forced_at = 0.0

    async def _fetch(self) -> dict[str, Any]:
        if self._fetcher is not None:
            return await self._fetcher()
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(self._jwks_url)
            response.raise_for_status()
            return response.json()

    async def _refresh(self) -> None:
        try:
            data = await self._fetch()
            keys = {
                entry["kid"]: jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(entry))
                for entry in data.get("keys", [])
                if entry.get("kid")
            }
            if keys:
                self._keys, self._fetched_at = keys, self._clock()
        except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
            if not self._keys:  # sin caché no se puede validar; con caché se sigue con las claves viejas
                raise AdmissionUnavailable() from error

    async def _force_refresh(self) -> None:
        """Refresco por kid desconocido o firma inválida, con enfriamiento (los tokens falsos no martillan al JWKS)."""
        now = self._clock()
        if now - self._forced_at < self._cooldown:
            return
        self._forced_at = now
        await self._refresh()

    async def verify(self, token: str | None, *, user_id: str, event_id: uuid.UUID) -> None:
        if token is None or not token.strip():
            raise AdmissionRequired()
        token = token.strip()
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise AdmissionRequired() from error
        kid = header.get("kid")
        if header.get("alg") != "ES256" or not kid:
            raise AdmissionRequired()

        if not self._keys or (self._clock() - self._fetched_at) >= self._ttl:
            await self._refresh()
        if kid not in self._keys:
            await self._force_refresh()
        if kid not in self._keys:
            raise AdmissionRequired()

        try:
            claims = self._decode(token, self._keys[kid])
        except jwt.InvalidSignatureError:
            await self._force_refresh()  # ¿el Waiting Room cambió la clave conservando el kid?
            try:
                claims = self._decode(token, self._keys[kid])
            except jwt.PyJWTError as error:
                raise AdmissionRequired() from error
        except jwt.PyJWTError as error:
            raise AdmissionRequired() from error

        if claims["exp"] + self._leeway < self._clock():  # el vencimiento se evalúa con el reloj inyectado
            raise AdmissionRequired()
        if str(claims["sub"]) != str(user_id) or str(claims["evt"]) != str(event_id):
            raise AdmissionRequired()

    def _decode(self, token: str, key: Any) -> dict[str, Any]:
        return jwt.decode(
            token,
            key,
            algorithms=["ES256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": REQUIRED_CLAIMS, "verify_exp": False},
        )

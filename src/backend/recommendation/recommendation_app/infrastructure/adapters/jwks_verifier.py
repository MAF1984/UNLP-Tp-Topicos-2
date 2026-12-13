"""Verificador JWT ES256 contra el endpoint JWKS de Identity Service (ADR 010)."""

import logging
import time
from typing import Any

import httpx
import jwt

from recommendation_app.application.ports import TokenVerifierPort

logger = logging.getLogger(__name__)


class JWKSVerifier(TokenVerifierPort):
    def __init__(
        self,
        *,
        jwks_url: str,
        issuer: str = "ticketera-identity",
        audience: str = "ticketera-api",
        cache_ttl_s: float = 300.0,
    ) -> None:
        self._jwks_url = jwks_url
        self._issuer = issuer
        self._audience = audience
        self._cache_ttl_s = cache_ttl_s
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0

    async def _refresh_keys(self) -> None:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(self._jwks_url)
            resp.raise_for_status()
            jwks = resp.json()
        parsed: dict[str, Any] = {}
        for jwk_dict in jwks.get("keys", []):
            kid = jwk_dict.get("kid")
            if kid:
                parsed[kid] = jwt.PyJWK.from_dict(jwk_dict).key
        self._keys = parsed
        self._fetched_at = time.monotonic()

    async def verify_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if not kid:
                return None
            if kid not in self._keys or (time.monotonic() - self._fetched_at) > self._cache_ttl_s:
                await self._refresh_keys()
            key = self._keys.get(kid)
            if key is None:
                return None
            return jwt.decode(
                token,
                key,
                algorithms=["ES256"],
                issuer=self._issuer,
                audience=self._audience,
            )
        except Exception:
            logger.debug("Token JWT inválido o JWKS no disponible", exc_info=True)
            return None

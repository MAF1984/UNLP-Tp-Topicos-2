"""Firma de los tokens de admisión: JWT ES256 (P-256) con clave propia del Waiting Room y su JWKS (design D5).

Misma mecánica que `JWTKeyManager` de Identity (claves por `kid`, solapamiento en la rotación), pero con otra
audiencia y otra clave: Ticketing solo conoce la pública, así que puede validar admisiones pero no emitirlas.
"""

import json
import uuid
from collections.abc import Mapping
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from waiting_room_app.application.ports import TokenSigner

ISSUER = "ticketera-waiting-room"
AUDIENCE = "ticketera-admission"


def _normalize_pem(pem: str) -> bytes:
    return pem.replace("\\n", "\n").encode("utf-8")


class AdmissionTokenSigner(TokenSigner):
    def __init__(
        self,
        private_key_pem: str = "",
        kid: str = "wr-key-1",
        *,
        previous_public_keys: Mapping[str, str] | None = None,
        allow_ephemeral: bool = False,
    ) -> None:
        self.kid = kid
        if private_key_pem and private_key_pem.strip():
            self._private_key = serialization.load_pem_private_key(_normalize_pem(private_key_pem), password=None)
        elif allow_ephemeral:
            self._private_key = ec.generate_private_key(ec.SECP256R1())
        else:
            raise RuntimeError("WR_SIGNING_KEY_PEM es obligatorio salvo WR_ALLOW_EPHEMERAL_KEY=true.")
        self._public_keys: dict[str, Any] = {kid: self._private_key.public_key()}
        for previous_kid, pem in (previous_public_keys or {}).items():
            if pem and pem.strip():
                self._public_keys[previous_kid] = serialization.load_pem_public_key(_normalize_pem(pem))

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "AdmissionTokenSigner":
        raw_previous = env.get("WR_PREVIOUS_PUBLIC_KEYS_PEM", "").strip()
        return cls(
            private_key_pem=env.get("WR_SIGNING_KEY_PEM", ""),
            kid=env.get("WR_SIGNING_KEY_ID", "wr-key-1"),
            previous_public_keys=json.loads(raw_previous) if raw_previous else None,
            allow_ephemeral=env.get("WR_ALLOW_EPHEMERAL_KEY", "false").strip().lower() == "true",
        )

    def sign(self, user_id: str, event_id: str, expires_at_ms: int) -> str:
        payload = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": user_id,
            "evt": event_id,
            "exp": expires_at_ms // 1000,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(payload, self._private_key, algorithm="ES256", headers={"kid": self.kid, "typ": "JWT"})

    def jwks(self) -> dict:
        keys = []
        for kid, public_key in self._public_keys.items():
            jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(public_key))
            keys.append({**jwk, "kid": kid, "use": "sig", "alg": "ES256"})
        return {"keys": keys}

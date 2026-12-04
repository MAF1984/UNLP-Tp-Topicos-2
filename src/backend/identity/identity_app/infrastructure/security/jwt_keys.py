import json
import os
import time
import uuid
from typing import Any
from uuid import UUID

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from identity_app.application.ports import TokenIssuerPort
from identity_app.domain.entities import Role


class JWTKeyManager(TokenIssuerPort):
    """Emisor y verificador ES256 (P-256) con exportación JWKS y soporte de rotación por kid."""

    def __init__(
        self,
        private_key_pem: str,
        kid: str = "key-2026-01",
        *,
        issuer: str = "ticketera-identity",
        audience: str = "ticketera-api",
        access_ttl_seconds: int = 900,
        leeway_seconds: int = 30,
        previous_public_keys: dict[str, str] | None = None,
        allow_ephemeral: bool = False,
    ) -> None:
        self.kid = kid
        self.issuer = issuer
        self.audience = audience
        self.access_ttl_seconds = access_ttl_seconds
        self.leeway_seconds = leeway_seconds

        if private_key_pem and private_key_pem.strip():
            pem_bytes = private_key_pem.replace("\\n", "\n").encode("utf-8")
            self._private_key = serialization.load_pem_private_key(pem_bytes, password=None)
        elif allow_ephemeral:
            self._private_key = ec.generate_private_key(ec.SECP256R1())
        else:
            raise RuntimeError(
                "JWT_PRIVATE_KEY_PEM es obligatorio salvo JWT_DEV_EPHEMERAL_KEY=true."
            )

        self._public_keys: dict[str, Any] = {self.kid: self._private_key.public_key()}
        for prev_kid, prev_pem in (previous_public_keys or {}).items():
            if prev_pem and prev_pem.strip():
                pub = serialization.load_pem_public_key(
                    prev_pem.replace("\\n", "\n").encode("utf-8")
                )
                self._public_keys[prev_kid] = pub

    @classmethod
    def from_env(cls) -> "JWTKeyManager":
        prev_raw = os.getenv("JWT_PREVIOUS_PUBLIC_KEYS_PEM", "").strip()
        prev_map: dict[str, str] = {}
        if prev_raw:
            try:
                prev_map = json.loads(prev_raw)
            except json.JSONDecodeError:
                prev_map = {"previous": prev_raw}

        return cls(
            private_key_pem=os.getenv("JWT_PRIVATE_KEY_PEM", ""),
            kid=os.getenv("JWT_KEY_ID", "key-2026-01"),
            issuer=os.getenv("JWT_ISSUER", "ticketera-identity"),
            audience=os.getenv("JWT_AUDIENCE", "ticketera-api"),
            previous_public_keys=prev_map,
            allow_ephemeral=os.getenv("JWT_DEV_EPHEMERAL_KEY", "false").lower() == "true",
        )

    def issue_access_token(self, user_id: UUID, role: Role) -> tuple[str, int]:
        now = int(time.time())
        payload = {
            "sub": str(user_id),
            "role": role.value,
            "iss": self.issuer,
            "aud": self.audience,
            "iat": now,
            "exp": now + self.access_ttl_seconds,
            "jti": str(uuid.uuid4()),
        }
        token = jwt.encode(
            payload,
            self._private_key,
            algorithm="ES256",
            headers={"kid": self.kid, "typ": "JWT"},
        )
        return token, self.access_ttl_seconds

    def verify_access_token(self, token: str) -> dict[str, Any]:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "ES256":
            raise jwt.InvalidAlgorithmError("Solo se acepta ES256.")
        kid = header.get("kid")
        key = self._public_keys.get(kid)
        if key is None:
            raise jwt.InvalidKeyError("kid desconocido.")
        return jwt.decode(
            token,
            key,
            algorithms=["ES256"],
            audience=self.audience,
            issuer=self.issuer,
            leeway=self.leeway_seconds,
            options={"require": ["sub", "role", "iss", "aud", "exp", "iat", "jti"]},
        )

    def export_jwks(self) -> dict[str, list[dict[str, Any]]]:
        keys = []
        for kid, pub_key in self._public_keys.items():
            jwk_dict = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(pub_key))
            jwk_dict["kid"] = kid
            jwk_dict["use"] = "sig"
            jwk_dict["alg"] = "ES256"
            keys.append(jwk_dict)
        return {"keys": keys}

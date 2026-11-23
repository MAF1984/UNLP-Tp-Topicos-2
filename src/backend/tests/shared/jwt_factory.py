import base64
import json
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


class TestJWTFactory:
    """Helper compartido para mintear tokens ES256 y exportar JWKS en tests."""

    __test__ = False

    def __init__(self, kid: str = "test-key-1", issuer: str = "ticketera-identity", audience: str = "ticketera-api"):
        self.kid = kid
        self.issuer = issuer
        self.audience = audience
        self._private_key = ec.generate_private_key(ec.SECP256R1())
        self._public_key = self._private_key.public_key()

    @property
    def private_key_pem(self) -> str:
        return self._private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")

    @property
    def public_key_pem(self) -> str:
        return self._public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    def jwks(self) -> dict:
        jwk_dict = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self._public_key))
        jwk_dict["kid"] = self.kid
        jwk_dict["use"] = "sig"
        jwk_dict["alg"] = "ES256"
        return {"keys": [jwk_dict]}

    def mint(
        self,
        sub: str = "usr-123",
        role: str = "client",
        *,
        exp_offset: int = 900,
        iss: str | None = None,
        aud: str | None = None,
        kid: str | None = None,
        alg: str = "ES256",
        secret: str = "insecure-hs256-secret-32-bytes!!",
        jti: str | None = None,
    ) -> str:
        now = int(time.time())
        payload = {
            "sub": sub,
            "role": role,
            "iss": iss if iss is not None else self.issuer,
            "aud": aud if aud is not None else self.audience,
            "iat": now,
            "exp": now + exp_offset,
            "jti": jti or str(uuid.uuid4()),
        }
        headers = {"kid": kid if kid is not None else self.kid, "alg": alg, "typ": "JWT"}

        if alg == "none":
            h_b64 = base64.urlsafe_b64encode(json.dumps(headers).encode()).rstrip(b"=").decode()
            p_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
            return f"{h_b64}.{p_b64}."

        if alg.startswith("HS"):
            return jwt.encode(payload, secret, algorithm=alg, headers={"kid": headers["kid"]})

        return jwt.encode(payload, self._private_key, algorithm=alg, headers={"kid": headers["kid"]})

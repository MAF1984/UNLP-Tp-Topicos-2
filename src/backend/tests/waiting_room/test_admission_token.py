"""Token de admisión ES256 y su JWKS (spec waiting-room-admission): claims, vida, rotación y clave obligatoria."""

import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from waiting_room_app.infrastructure.security.admission_tokens import (
    AUDIENCE,
    ISSUER,
    AdmissionTokenSigner,
)


def _pem(private_key) -> str:
    return private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _public(jwk: dict):
    return jwt.algorithms.ECAlgorithm.from_jwk(jwk)


def _verify(token: str, jwks: dict) -> dict:
    kid = jwt.get_unverified_header(token)["kid"]
    jwk = next(k for k in jwks["keys"] if k["kid"] == kid)
    return jwt.decode(token, _public(jwk), algorithms=["ES256"], audience=AUDIENCE, issuer=ISSUER)


def _expiry_ms(seconds: int = 600) -> int:
    return int((time.time() + seconds) * 1000)


def test_el_token_lleva_los_claims_del_adr_y_vence_a_los_10_minutos():
    signer = AdmissionTokenSigner(private_key_pem=_pem(ec.generate_private_key(ec.SECP256R1())), kid="wr-1")
    expires_ms = _expiry_ms()

    token = signer.sign("user-1", "evt-1", expires_ms)
    claims = _verify(token, signer.jwks())

    assert (claims["iss"], claims["aud"]) == ("ticketera-waiting-room", "ticketera-admission")
    assert (claims["sub"], claims["evt"]) == ("user-1", "evt-1")
    assert claims["exp"] == expires_ms // 1000
    assert uuid.UUID(claims["jti"]) and jwt.get_unverified_header(token) == {"alg": "ES256", "typ": "JWT", "kid": "wr-1"}


def test_cada_token_tiene_su_propio_jti():
    signer = AdmissionTokenSigner(allow_ephemeral=True)

    tokens = [signer.sign("u", "e", _expiry_ms()) for _ in range(3)]

    assert len({jwt.decode(t, options={"verify_signature": False})["jti"] for t in tokens}) == 3


def test_el_jwks_publica_la_clave_publica_sin_material_privado():
    signer = AdmissionTokenSigner(allow_ephemeral=True, kid="wr-9")

    (key,) = signer.jwks()["keys"]

    assert (key["kty"], key["crv"], key["kid"], key["alg"], key["use"]) == ("EC", "P-256", "wr-9", "ES256", "sig")
    assert "d" not in key


def test_un_token_vencido_o_con_otra_audiencia_no_valida():
    signer = AdmissionTokenSigner(allow_ephemeral=True)
    expired = signer.sign("u", "e", int((time.time() - 120) * 1000))

    with pytest.raises(jwt.ExpiredSignatureError):
        _verify(expired, signer.jwks())
    valid = signer.sign("u", "e", _expiry_ms())
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(valid, _public(signer.jwks()["keys"][0]), algorithms=["ES256"], audience="ticketera-api", issuer=ISSUER)


def test_durante_la_rotacion_el_jwks_conserva_la_clave_anterior():
    old_key = ec.generate_private_key(ec.SECP256R1())
    old_signer = AdmissionTokenSigner(private_key_pem=_pem(old_key), kid="wr-1")
    old_token = old_signer.sign("u", "e", _expiry_ms())
    old_public_pem = old_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()

    new_signer = AdmissionTokenSigner(
        private_key_pem=_pem(ec.generate_private_key(ec.SECP256R1())), kid="wr-2", previous_public_keys={"wr-1": old_public_pem}
    )
    jwks = new_signer.jwks()

    assert {k["kid"] for k in jwks["keys"]} == {"wr-1", "wr-2"}
    assert _verify(old_token, jwks)["sub"] == "u"  # un token emitido antes de rotar sigue validando
    assert _verify(new_signer.sign("u", "e", _expiry_ms()), jwks)["sub"] == "u"


def test_sin_clave_el_arranque_falla_nombrando_la_variable_salvo_que_se_permita_la_efimera():
    with pytest.raises(RuntimeError, match="WR_SIGNING_KEY_PEM"):
        AdmissionTokenSigner(private_key_pem="")

    assert AdmissionTokenSigner(private_key_pem="", allow_ephemeral=True).jwks()["keys"]


def test_se_construye_desde_el_entorno_con_pem_de_una_linea():
    pem = _pem(ec.generate_private_key(ec.SECP256R1())).replace("\n", "\\n")

    signer = AdmissionTokenSigner.from_env({"WR_SIGNING_KEY_PEM": pem, "WR_SIGNING_KEY_ID": "wr-env"})

    assert signer.jwks()["keys"][0]["kid"] == "wr-env"
    with pytest.raises(RuntimeError, match="WR_SIGNING_KEY_PEM"):
        AdmissionTokenSigner.from_env({})
    assert AdmissionTokenSigner.from_env({"WR_ALLOW_EPHEMERAL_KEY": "true"}).jwks()["keys"]


@pytest.mark.asyncio
async def test_el_servicio_publica_el_jwks_sin_autenticacion_y_sin_material_privado():
    from httpx import ASGITransport, AsyncClient

    from waiting_room_app.main import create_app

    signer = AdmissionTokenSigner(allow_ephemeral=True, kid="wr-http")

    async with AsyncClient(transport=ASGITransport(app=create_app(signer=signer)), base_url="http://wr") as client:
        response = await client.get("/.well-known/jwks.json")

    assert response.status_code == 200
    (key,) = response.json()["keys"]
    assert key["kid"] == "wr-http" and "d" not in key

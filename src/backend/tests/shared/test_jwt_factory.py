import jwt
import pytest
from shared.jwt_factory import TestJWTFactory


def test_jwt_factory_valid_token_decodes_with_public_key():
    factory = TestJWTFactory()
    token = factory.mint(sub="usr-42", role="admin")
    decoded = jwt.decode(
        token,
        factory.public_key_pem,
        algorithms=["ES256"],
        audience="ticketera-api",
        issuer="ticketera-identity",
    )
    assert decoded["sub"] == "usr-42"
    assert decoded["role"] == "admin"
    assert factory.jwks()["keys"][0]["kid"] == "test-key-1"


def test_jwt_factory_overrides_produce_invalid_tokens():
    factory = TestJWTFactory()

    expired = factory.mint(exp_offset=-60)
    with pytest.raises(jwt.ExpiredSignatureError):
        jwt.decode(expired, factory.public_key_pem, algorithms=["ES256"], audience="ticketera-api")

    wrong_aud = factory.mint(aud="other-api")
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(wrong_aud, factory.public_key_pem, algorithms=["ES256"], audience="ticketera-api")

    alg_none = factory.mint(alg="none")
    with pytest.raises(jwt.InvalidAlgorithmError):
        jwt.decode(alg_none, factory.public_key_pem, algorithms=["ES256"], audience="ticketera-api")

    hs256 = factory.mint(alg="HS256")
    with pytest.raises(jwt.InvalidAlgorithmError):
        jwt.decode(hs256, factory.public_key_pem, algorithms=["ES256"], audience="ticketera-api")

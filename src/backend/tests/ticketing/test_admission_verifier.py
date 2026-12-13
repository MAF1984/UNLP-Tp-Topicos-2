"""Validación local del token de admisión (spec ticketing-admission-control): claims, claves cacheadas y degradación.

El token lo firma un emisor propio de los tests (ES256 con PyJWT), no el código del Waiting Room: así el contrato
es el del ADR 003 y no una dependencia entre servicios."""

import json
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from ticketing_app.domain.errors import AdmissionRequired, AdmissionUnavailable
from ticketing_app.infrastructure.adapters.admission_verifier import JWKSAdmissionVerifier

ISSUER, AUDIENCE = "ticketera-waiting-room", "ticketera-admission"
USER, EVENT = str(uuid.uuid4()), uuid.uuid4()


class Issuer:
    def __init__(self, kid: str = "wr-1") -> None:
        self.kid = kid
        self.key = ec.generate_private_key(ec.SECP256R1())

    def jwks(self) -> dict:
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "ES256"}]}

    def token(self, *, sub: str = USER, evt: str | None = None, exp_in: int = 600, iss: str = ISSUER,
              aud: str = AUDIENCE, kid: str | None = None, now: float | None = None) -> str:
        issued = int(now if now is not None else time.time())
        claims = {"iss": iss, "aud": aud, "sub": sub, "evt": evt or str(EVENT), "exp": issued + exp_in, "jti": str(uuid.uuid4())}
        return jwt.encode(claims, self.key, algorithm="ES256", headers={"kid": kid or self.kid})


class Fetcher:
    def __init__(self, issuer: Issuer) -> None:
        self.issuer, self.calls, self.fail = issuer, 0, False

    async def __call__(self) -> dict:
        self.calls += 1
        if self.fail:
            raise OSError("waiting-room caído")
        return self.issuer.jwks()


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def issuer() -> Issuer:
    return Issuer()


@pytest.fixture
def fetcher(issuer) -> Fetcher:
    return Fetcher(issuer)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def verifier(fetcher, clock) -> JWKSAdmissionVerifier:
    return JWKSAdmissionVerifier(jwks_fetcher=fetcher, clock=clock, unknown_kid_cooldown_seconds=0)


async def check(verifier, token, *, user: str = USER, event: uuid.UUID = EVENT) -> None:
    await verifier.verify(token, user_id=user, event_id=event)


@pytest.mark.asyncio
async def test_un_token_valido_para_ese_usuario_y_evento_se_acepta(verifier, issuer):
    await check(verifier, issuer.token())


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, "", "   ", "no-es-un-jwt", "a.b.c"])
async def test_falta_o_esta_mal_formado_es_admission_required(verifier, token):
    with pytest.raises(AdmissionRequired):
        await check(verifier, token)


@pytest.mark.asyncio
async def test_firma_de_otra_clave_es_admission_required(verifier):
    with pytest.raises(AdmissionRequired):
        await check(verifier, Issuer(kid="wr-1").token())  # mismo kid, otra clave: no es la publicada


@pytest.mark.asyncio
@pytest.mark.parametrize("claims", [{"iss": "otro"}, {"aud": "ticketera-api"}, {"sub": str(uuid.uuid4())}, {"evt": str(uuid.uuid4())}])
async def test_claims_que_no_coinciden_son_admission_required(verifier, issuer, claims):
    with pytest.raises(AdmissionRequired):
        await check(verifier, issuer.token(**claims))


@pytest.mark.asyncio
async def test_un_token_vencido_es_admission_required_segun_el_reloj_inyectado(verifier, issuer, clock):
    token = issuer.token(exp_in=60, now=clock.now)
    await check(verifier, token)

    clock.now += 91  # 60 s de vida + 30 s de tolerancia

    with pytest.raises(AdmissionRequired):
        await check(verifier, token)


@pytest.mark.asyncio
async def test_acepta_hasta_30_s_de_desfase_de_reloj(verifier, issuer, clock):
    token = issuer.token(exp_in=60, now=clock.now)
    clock.now += 80  # venció hace 20 s: dentro del leeway de 30 s

    await check(verifier, token)


@pytest.mark.asyncio
async def test_no_acepta_otro_algoritmo(verifier):
    forged = jwt.encode({"sub": USER, "evt": str(EVENT), "iss": ISSUER, "aud": AUDIENCE, "exp": time.time() + 600},
                        "secreto-hmac-de-32-bytes-para-pyjwt!!", algorithm="HS256", headers={"kid": "wr-1"})

    with pytest.raises(AdmissionRequired):
        await check(verifier, forged)


@pytest.mark.asyncio
async def test_las_claves_se_cachean_y_no_hay_llamadas_por_solicitud(verifier, issuer, fetcher):
    token = issuer.token()

    for _ in range(100):
        await check(verifier, token)

    assert fetcher.calls == 1


@pytest.mark.asyncio
async def test_un_kid_desconocido_refresca_el_jwks_una_vez_y_acepta_si_esta_publicado(fetcher, clock):
    verifier = JWKSAdmissionVerifier(jwks_fetcher=fetcher, clock=clock, unknown_kid_cooldown_seconds=0)
    await check(verifier, fetcher.issuer.token())
    rotated = Issuer(kid="wr-2")
    fetcher.issuer = rotated  # el Waiting Room rotó la clave y ya publica la nueva

    await check(verifier, rotated.token())

    assert fetcher.calls == 2


@pytest.mark.asyncio
async def test_la_clave_reemplazada_con_el_mismo_kid_se_recupera_con_un_refresco(fetcher, clock):
    verifier = JWKSAdmissionVerifier(jwks_fetcher=fetcher, clock=clock, unknown_kid_cooldown_seconds=0)
    await check(verifier, fetcher.issuer.token())
    restarted = Issuer(kid="wr-1")  # el Waiting Room reinició con una clave efímera nueva y el mismo kid
    fetcher.issuer = restarted

    await check(verifier, restarted.token())

    assert fetcher.calls == 2


@pytest.mark.asyncio
async def test_el_refresco_por_firma_invalida_respeta_el_cooldown(fetcher, clock):
    verifier = JWKSAdmissionVerifier(jwks_fetcher=fetcher, clock=clock, unknown_kid_cooldown_seconds=30)
    await check(verifier, fetcher.issuer.token())

    for _ in range(5):
        with pytest.raises(AdmissionRequired):
            await check(verifier, Issuer(kid="wr-1").token())

    assert fetcher.calls <= 2  # un tráfico de tokens falsos no puede disparar un refresco por solicitud


@pytest.mark.asyncio
async def test_con_el_jwks_inalcanzable_y_sin_claves_es_admission_unavailable(fetcher, issuer, clock):
    fetcher.fail = True
    verifier = JWKSAdmissionVerifier(jwks_fetcher=fetcher, clock=clock)

    with pytest.raises(AdmissionUnavailable):
        await check(verifier, issuer.token())


@pytest.mark.asyncio
async def test_con_claves_en_cache_sigue_validando_aunque_el_waiting_room_caiga(verifier, issuer, fetcher, clock):
    token = issuer.token(exp_in=7200)
    await check(verifier, token)
    fetcher.fail = True
    clock.now += 3600  # vence la caché (10 min): se intenta refrescar y falla

    await check(verifier, token)  # stale-if-error: conserva las claves que ya tenía

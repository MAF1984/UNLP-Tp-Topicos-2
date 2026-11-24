"""ADR 010 rev. 3: Ticketing valida localmente el JWT ES256 de Identity contra su JWKS (caché 10 min, cooldown 30 s)."""

import uuid

import httpx
import pytest

from tests.shared.jwt_factory import TestJWTFactory
from tests.ticketing.support_ticketing import USER_A

pytestmark = pytest.mark.asyncio


class Clock:
    """Reloj monótono controlable para la caché y el cooldown, sin dormir."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_verifier(factory, clock=None, fetches=None, fail=False, factories=None):
    from ticketing_app.infrastructure.adapters.jwks_verifier import JWKSVerifier

    async def fetch() -> dict:
        if fetches is not None:
            fetches.append(1)
        if fail:
            raise httpx.ConnectError("Identity caído")
        return (factories[-1] if factories else factory).jwks()

    return JWKSVerifier(
        jwks_fetcher=fetch, issuer="ticketera-identity", audience="ticketera-api", monotonic=clock or Clock()
    )


async def test_un_token_valido_devuelve_la_identidad_con_el_rol_en_minuscula():
    """
    GIVEN un JWT ES256 con kid, sub UUID y rol client, firmado por Identity
    WHEN se verifica
    THEN devuelve la identidad (sub, rol) y no pide el JWKS más de una vez para tokens consecutivos
    """
    factory, fetches = TestJWTFactory(), []
    verifier = make_verifier(factory, fetches=fetches)
    for _ in range(3):
        identity = await verifier.verify(factory.mint(sub=USER_A, role="client"))
    assert (identity.user_id, identity.role.value) == (USER_A, "client") and len(fetches) == 1


@pytest.mark.parametrize("role", ["client", "event_owner", "admin"])
async def test_reconoce_los_tres_roles_de_identity(role):
    """GIVEN tokens con cada rol de Identity WHEN se verifican THEN el rol se conserva (solo client podrá comprar)"""
    factory = TestJWTFactory()
    identity = await make_verifier(factory).verify(factory.mint(sub=USER_A, role=role))
    assert identity.role.value == role and identity.can_purchase == (role == "client")


@pytest.mark.parametrize(
    "claims",
    [{"exp_offset": -3600}, {"iss": "x"}, {"aud": "x"}, {"alg": "HS256"}, {"alg": "none"}, {"kid": "otro"}, {"sub": "juan"},
     {"role": "superuser"}],
)
async def test_un_token_invalido_lanza_unauthenticated(claims):
    """GIVEN un token vencido, de otro emisor/audiencia, con alg débil, kid desconocido, sub no UUID o rol desconocido WHEN se verifica THEN Unauthenticated"""
    from ticketing_app.domain.errors import Unauthenticated

    factory = TestJWTFactory()
    with pytest.raises(Unauthenticated):
        await make_verifier(factory).verify(factory.mint(sub=claims.pop("sub", USER_A), **claims))


async def test_exige_los_claims_sub_role_iss_aud_exp_iat_y_jti_y_el_kid():
    """
    GIVEN tokens a los que les falta un claim obligatorio (sub, role, iss, aud, exp, iat, jti) o el kid
    WHEN se verifican
    THEN todos son Unauthenticated
    """
    import jwt as pyjwt

    from ticketing_app.domain.errors import Unauthenticated

    factory, now = TestJWTFactory(), 2_000_000_000
    full = {"sub": USER_A, "role": "client", "iss": "ticketera-identity", "aud": "ticketera-api", "iat": now - 10,
            "exp": now + 900, "jti": str(uuid.uuid4())}
    verifier = make_verifier(factory)
    for missing in full:
        claims = {k: v for k, v in full.items() if k != missing}
        token = pyjwt.encode(claims, factory._private_key, algorithm="ES256", headers={"kid": factory.kid})
        with pytest.raises(Unauthenticated):
            await verifier.verify(token)
    no_kid = pyjwt.encode(full, factory._private_key, algorithm="ES256")
    with pytest.raises(Unauthenticated):
        await verifier.verify(no_kid)


async def test_la_cache_del_jwks_dura_10_minutos():
    """
    GIVEN claves en caché
    WHEN pasan 9 minutos y luego 10
    THEN a los 9 no se vuelve a pedir el JWKS y a los 10 sí
    """
    factory, clock, fetches = TestJWTFactory(), Clock(), []
    verifier = make_verifier(factory, clock, fetches)
    await verifier.verify(factory.mint(sub=USER_A))
    clock.now += 9 * 60
    await verifier.verify(factory.mint(sub=USER_A))
    assert len(fetches) == 1
    clock.now += 60
    await verifier.verify(factory.mint(sub=USER_A))
    assert len(fetches) == 2


async def test_un_kid_desconocido_refresca_una_vez_cada_30_segundos():
    """
    GIVEN un token con un kid que el JWKS no tiene
    WHEN llegan 5 tokens así seguidos, y otro después de 31 s
    THEN el JWKS se refresca una sola vez en los primeros 30 s (cooldown) y de nuevo pasado el cooldown
    """
    from ticketing_app.domain.errors import Unauthenticated

    factory, clock, fetches = TestJWTFactory(), Clock(), []
    verifier = make_verifier(factory, clock, fetches)
    await verifier.verify(factory.mint(sub=USER_A))  # carga fría: 1 pedido
    for _ in range(5):
        with pytest.raises(Unauthenticated):
            await verifier.verify(factory.mint(sub=USER_A, kid="rotada"))
    assert len(fetches) == 2  # carga fría + un refresco por kid desconocido
    clock.now += 31
    with pytest.raises(Unauthenticated):
        await verifier.verify(factory.mint(sub=USER_A, kid="rotada"))
    assert len(fetches) == 3


async def test_una_clave_rotada_se_aprende_al_ver_su_kid():
    """GIVEN Identity rotó su clave (kid nuevo) WHEN llega un token con el kid nuevo THEN se refresca el JWKS y se acepta"""
    old, new = TestJWTFactory(kid="k1"), TestJWTFactory(kid="k2")
    factories = [old]
    verifier = make_verifier(old, factories=factories)
    await verifier.verify(old.mint(sub=USER_A))
    factories.append(new)
    assert (await verifier.verify(new.mint(sub=USER_A))).user_id == USER_A


async def test_sin_cache_y_con_identity_caido_lanza_auth_unavailable():
    """GIVEN el JWKS inalcanzable y la caché fría WHEN se verifica un token THEN AuthUnavailable (503), no Unauthenticated"""
    from ticketing_app.domain.errors import AuthUnavailable

    factory = TestJWTFactory()
    with pytest.raises(AuthUnavailable):
        await make_verifier(factory, fail=True).verify(factory.mint(sub=USER_A))


async def test_con_la_cache_vencida_e_identity_caido_sigue_validando_con_las_claves_viejas():
    """
    GIVEN claves en caché que ya vencieron y un Identity caído
    WHEN llega un token válido
    THEN se acepta con las claves viejas (stale-if-error): Identity caído no tumba las compras
    """
    factory, clock = TestJWTFactory(), Clock()
    state = {"fail": False}

    from ticketing_app.infrastructure.adapters.jwks_verifier import JWKSVerifier

    async def fetch() -> dict:
        if state["fail"]:
            raise httpx.ConnectError("caído")
        return factory.jwks()

    verifier = JWKSVerifier(jwks_fetcher=fetch, issuer="ticketera-identity", audience="ticketera-api", monotonic=clock)
    await verifier.verify(factory.mint(sub=USER_A))
    state["fail"] = True
    clock.now += 3600
    assert (await verifier.verify(factory.mint(sub=USER_A))).user_id == USER_A

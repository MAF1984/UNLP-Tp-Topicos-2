"""POST /holds con sala de espera (spec ticketing-admission-control): 403 ADMISSION_REQUIRED, 503 y eventos sin cola."""

import uuid

import pytest
from sqlalchemy import text

from tests.ticketing.support_ticketing import (
    USER_A,
    USER_B,
    assert_error,
    hold_payload,
    make_event,
    open_client,
    post_order,
    scalar,
    seed_event,
)
from tests.ticketing.test_admission_verifier import Fetcher, Issuer
from ticketing_app.infrastructure.adapters.admission_verifier import JWKSAdmissionVerifier

TOKEN_HEADER = "X-Admission-Token"


class Env:
    def __init__(self, make_app, clock) -> None:
        self.issuer, self.clock = Issuer(), clock
        self.fetcher = Fetcher(self.issuer)
        self.verifier = JWKSAdmissionVerifier(
            jwks_fetcher=self.fetcher, clock=lambda: clock.now().timestamp(), unknown_kid_cooldown_seconds=0
        )
        self.app = make_app(admission_verifier=self.verifier)

    def token(self, event, *, user: str = USER_A, exp_in: int = 600, **claims) -> str:
        return self.issuer.token(sub=user, evt=event.event_id, exp_in=exp_in, now=self.clock.now().timestamp(), **claims)


@pytest.fixture
def env(make_app, clock) -> Env:
    return Env(make_app, clock)


async def hold(client, event, token=None, key=None):
    headers = {"Idempotency-Key": key or str(uuid.uuid4()), **({TOKEN_HEADER: token} if token is not None else {})}
    return await client.post("/holds", json=hold_payload(event, seats=("A1",)), headers=headers)


async def holds_count(engine) -> int:
    return await scalar(engine, "SELECT count(*) FROM hold")


@pytest.mark.asyncio
async def test_sin_token_un_evento_con_cola_responde_403_y_no_reserva_nada(env, engine):
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))

    async with open_client(env.app) as client:
        response = await hold(client, event)

    assert_error(response, 403, "ADMISSION_REQUIRED")
    assert await holds_count(engine) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["otro_usuario", "otro_evento", "vencido", "mal_formado", "vacio"])
async def test_un_token_que_no_corresponde_responde_403(env, engine, case):
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))
    tokens = {
        "otro_usuario": env.token(event, user=USER_B),
        "otro_evento": env.issuer.token(sub=USER_A, evt=str(uuid.uuid4()), now=env.clock.now().timestamp()),
        "vencido": env.token(event, exp_in=-120),
        "mal_formado": "esto-no-es-un-jwt",
        "vacio": "",
    }

    async with open_client(env.app) as client:
        response = await hold(client, event, tokens[case])

    assert_error(response, 403, "ADMISSION_REQUIRED")
    assert await holds_count(engine) == 0


@pytest.mark.asyncio
async def test_con_un_token_valido_el_hold_se_crea(env, engine):
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))

    async with open_client(env.app) as client:
        response = await hold(client, event, env.token(event))

    assert response.status_code == 201 and response.json()["status"] == "HELD"
    assert await holds_count(engine) == 1


@pytest.mark.asyncio
async def test_un_evento_sin_cola_no_evalua_el_token_aunque_sea_invalido(env, engine):
    event = await seed_event(engine, make_event(seats=("A1", "A2"), requires_queue=False))

    async with open_client(env.app) as client:
        with_garbage = await hold(client, event, "token-invalido")
        without = await client.post(
            "/holds", json=hold_payload(event, seats=("A2",)), headers={"Idempotency-Key": str(uuid.uuid4())}
        )

    assert with_garbage.status_code == 201 and without.status_code == 201
    assert env.fetcher.calls == 0  # ni siquiera se pidieron las claves


@pytest.mark.asyncio
async def test_un_evento_sin_proyeccion_se_comporta_como_antes(env, engine):
    # sin `event_sale` (inventario sembrado sin proyección de Catalog) no hay cola que exigir
    event = make_event(seats=("A1",))
    await seed_event(engine, event)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM event_sale WHERE event_id = :e"), {"e": event.event_id})

    async with open_client(env.app) as client:
        response = await hold(client, event)

    assert response.status_code == 201


@pytest.mark.asyncio
async def test_el_reintento_idempotente_tras_el_vencimiento_devuelve_el_201_original(env, engine):
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))
    key, token = str(uuid.uuid4()), env.token(event, exp_in=600)

    async with open_client(env.app) as client:
        first = await hold(client, event, token, key)
        env.clock.advance(minutes=12)  # el token ya venció
        retry = await hold(client, event, token, key)

    assert first.status_code == 201
    assert retry.status_code == 201 and retry.headers.get("Idempotent-Replay") == "true"
    assert retry.json() == first.json() and await holds_count(engine) == 1


@pytest.mark.asyncio
async def test_un_403_no_consume_la_clave_y_se_puede_reintentar_con_el_token(env, engine):
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))
    key = str(uuid.uuid4())

    async with open_client(env.app) as client:
        denied = await hold(client, event, None, key)
        retry = await hold(client, event, env.token(event), key)  # mismo Idempotency-Key, ahora con el token

    assert_error(denied, 403, "ADMISSION_REQUIRED")
    assert retry.status_code == 201 and "Idempotent-Replay" not in retry.headers
    assert await scalar(engine, "SELECT count(*) FROM idempotency_key WHERE key = :k", k=key) == 1


@pytest.mark.asyncio
async def test_sin_claves_del_waiting_room_solo_los_eventos_con_cola_responden_503(env, engine):
    queued = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))
    free = await seed_event(engine, make_event(seats=("A1",), requires_queue=False))
    token = env.token(queued)
    env.fetcher.fail = True  # arranque en frío con el JWKS inalcanzable

    async with open_client(env.app) as client:
        blocked = await hold(client, queued, token)
        open_event = await hold(client, free)

    assert_error(blocked, 503, "ADMISSION_UNAVAILABLE")
    assert open_event.status_code == 201
    assert await holds_count(engine) == 1


@pytest.mark.asyncio
async def test_la_orden_no_exige_token_porque_ya_nace_de_un_hold_admitido(env, engine, make_app, clock):
    from tests.ticketing.fakes_ticketing import FakePaymentsClient

    payments = FakePaymentsClient()
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})
    event = await seed_event(engine, make_event(seats=("A1",), requires_queue=True))
    app = make_app(admission_verifier=env.verifier, payments_client=payments)

    async with open_client(app) as client:
        created = await hold(client, event, env.token(event))
        order = await post_order(client, created.json()["hold_id"])  # sin X-Admission-Token

    assert created.status_code == 201 and order.status_code == 202, order.text

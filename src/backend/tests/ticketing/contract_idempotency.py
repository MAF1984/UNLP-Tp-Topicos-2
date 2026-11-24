"""Contrato del IdempotencyStore (D6): lo cumplen el fake en memoria y el adaptador PostgreSQL (tareas 4.2 y 6.2)."""

import uuid

from ticketing_app.application.ports import IdempotencyOutcome, IdempotencyRequest

USER_1, USER_2 = str(uuid.uuid4()), str(uuid.uuid4())
Out = IdempotencyOutcome


def req(key: str = "k1", user: str = USER_1, body_hash: str = "h1", route: str = "/orders") -> IdempotencyRequest:
    return IdempotencyRequest(user_id=user, method="POST", route=route, key=key, request_hash=body_hash)


async def check_branches(store, clock) -> None:
    """STARTED -> IN_PROGRESS -> REPLAY; otro hash -> REUSED; release libera; otro usuario es independiente."""
    assert (await store.begin(req(), clock.now())).outcome == Out.STARTED

    in_progress = await store.begin(req(), clock.now())
    assert in_progress.outcome == Out.IN_PROGRESS and in_progress.retry_after >= 1

    await store.complete(req(), 202, {"order_id": "o1"}, clock.now())
    replay = await store.begin(req(), clock.now())
    assert (replay.outcome, replay.response_status, replay.response_body) == (Out.REPLAY, 202, {"order_id": "o1"})
    assert (await store.begin(req(body_hash="otro"), clock.now())).outcome == Out.REUSED
    assert (await store.begin(req(user=USER_2), clock.now())).outcome == Out.STARTED
    assert (await store.begin(req(route="/holds"), clock.now())).outcome == Out.STARTED  # la ruta es parte de la clave

    await store.release(req())
    assert (await store.begin(req(), clock.now())).outcome == Out.STARTED


async def check_lock_and_retention(store, clock) -> None:
    """Un lock vencido se retoma, un hash distinto no se retoma, y a las 24 h la clave se trata como nueva."""
    await store.begin(req(key="a"), clock.now())
    await store.begin(req(key="b"), clock.now())
    await store.complete(req(key="b"), 202, {}, clock.now())

    clock.advance(seconds=31)
    assert (await store.begin(req(key="a", body_hash="distinto"), clock.now())).outcome == Out.REUSED
    assert (await store.begin(req(key="a"), clock.now())).outcome == Out.STARTED  # retoma el lock vencido
    assert (await store.begin(req(key="b"), clock.now())).outcome == Out.REPLAY

    clock.advance(hours=24)
    assert (await store.begin(req(key="b"), clock.now())).outcome == Out.STARTED


async def check_purge(store, clock) -> None:
    """purge_expired borra solo las claves de más de 24 h y devuelve cuántas borró."""
    await store.begin(req(key="vieja"), clock.now())
    await store.complete(req(key="vieja"), 202, {}, clock.now())
    clock.advance(hours=23)
    await store.begin(req(key="reciente"), clock.now())
    await store.complete(req(key="reciente"), 202, {"ok": True}, clock.now())
    assert await store.purge_expired(clock.now()) == 0

    clock.advance(hours=1, seconds=1)
    assert await store.purge_expired(clock.now()) == 1
    assert await store.purge_expired(clock.now()) == 0
    assert (await store.begin(req(key="reciente"), clock.now())).outcome == Out.REPLAY  # sigue vigente
    assert (await store.begin(req(key="vieja"), clock.now())).outcome == Out.STARTED  # ya no existe

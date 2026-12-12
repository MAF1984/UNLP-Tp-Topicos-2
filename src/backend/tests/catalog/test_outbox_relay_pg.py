"""Relay del outbox de Catalog contra PostgreSQL: orden por seq y exclusión entre relays (FOR UPDATE SKIP LOCKED)."""

import asyncio
import json
from uuid import uuid4

import pytest
from catalog.fakes import FakePublisher
from catalog_app.application.outbox_relay import OutboxRelay
from catalog_app.infrastructure.db.relay import PostgresRelayUnitOfWork
from sqlalchemy import text

CAPACITY = "catalog.section.capacity_changed.v1"


async def _add(session_factory, count: int, *, trace_id: str | None = None) -> list[str]:
    ids = []
    async with session_factory() as session:
        for n in range(count):
            row_id = uuid4()
            ids.append(str(row_id))
            await session.execute(
                text(
                    "INSERT INTO catalog.outbox (id, event_type, aggregate_id, payload, trace_id) "
                    "VALUES (:id, :t, :a, CAST(:p AS jsonb), :trace)"
                ),
                {"id": row_id, "t": CAPACITY, "a": uuid4(), "p": json.dumps({"n": n}), "trace": trace_id},
            )
        await session.commit()
    return ids


def _relay(session_factory, publisher):
    return OutboxRelay(lambda: PostgresRelayUnitOfWork(session_factory), publisher)


async def _scalar(session_factory, sql: str, **params):
    async with session_factory() as session:
        return (await session.execute(text(sql), params)).scalar_one()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_publica_en_orden_de_seq_y_marca_published_at(session_factory):
    ids = await _add(session_factory, 3, trace_id="trace-1")
    publisher = FakePublisher()

    assert await _relay(session_factory, publisher).run_once() == 3

    assert [m.message_id for m in publisher.published] == ids
    assert all(m.trace_id == "trace-1" and m.version == 1 for m in publisher.published)
    assert await _scalar(session_factory, "SELECT count(*) FROM catalog.outbox WHERE published_at IS NULL") == 0
    assert await _relay(session_factory, publisher).run_once() == 0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_la_falla_registra_attempts_y_last_error_y_corta_la_corrida(session_factory):
    ids = await _add(session_factory, 2)
    publisher = FakePublisher(fail_times=1)
    relay = _relay(session_factory, publisher)

    assert await relay.run_once() == 0
    first = await _scalar(
        session_factory, "SELECT attempts FROM catalog.outbox WHERE id = :id", id=ids[0]
    )
    second = await _scalar(
        session_factory, "SELECT attempts FROM catalog.outbox WHERE id = :id", id=ids[1]
    )
    assert (first, second) == (1, 0)
    assert "caído" in await _scalar(
        session_factory, "SELECT last_error FROM catalog.outbox WHERE id = :id", id=ids[0]
    )

    assert await relay.run_once() == 2
    assert [m.message_id for m in publisher.published] == ids


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dos_relays_en_paralelo_no_publican_la_misma_fila(session_factory):
    await _add(session_factory, 20)
    publisher = FakePublisher()
    original = publisher.publish

    async def slow_publish(message):
        await asyncio.sleep(0.05)  # mantiene bloqueadas las filas reclamadas mientras el otro relay reclama
        await original(message)

    publisher.publish = slow_publish
    counts = await asyncio.gather(
        _relay(session_factory, publisher).run_once(batch_size=10),
        _relay(session_factory, publisher).run_once(batch_size=10),
    )

    assert sum(counts) == 20
    ids = [m.message_id for m in publisher.published]
    assert len(ids) == 20 and len(set(ids)) == 20

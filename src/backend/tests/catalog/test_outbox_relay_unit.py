"""Relay del outbox de Catalog (spec catalog-event-relay) con un publicador y un outbox en memoria."""

import asyncio
import logging

import pytest
from catalog.fakes import FakePublisher, FakeRelayStore, FakeRelayUnitOfWork
from catalog_app.application.outbox_relay import OutboxRelay

from tests.shared.catalog_event_contract import assert_valid_catalog_envelope
from tests.shared.catalog_event_samples import ALL_SAMPLES, EVENT_ID

PUBLISHED = "catalog.event.published.v1"
CAPACITY = "catalog.section.capacity_changed.v1"


def _relay(store, publisher):
    return OutboxRelay(lambda: FakeRelayUnitOfWork(store), publisher)


@pytest.mark.asyncio
async def test_publica_en_orden_por_seq_y_marca_published_at():
    store, publisher = FakeRelayStore(), FakePublisher()
    for event_type in (PUBLISHED, CAPACITY, CAPACITY):
        store.add(event_type, ALL_SAMPLES[event_type]())

    assert await _relay(store, publisher).run_once() == 3

    assert [m.message_id for m in publisher.published] == [str(r["id"]) for r in store.rows]
    assert all(r["published_at"] is not None for r in store.rows)
    assert await _relay(store, publisher).run_once() == 0


@pytest.mark.asyncio
async def test_envelope_con_version_del_sufijo_y_valido_contra_el_contrato():
    store, publisher = FakeRelayStore(), FakePublisher()
    row = store.add(CAPACITY, ALL_SAMPLES[CAPACITY](), trace_id="a" * 32, aggregate_id=EVENT_ID)

    await _relay(store, publisher).run_once()

    (message,) = publisher.published
    envelope = message.to_envelope()
    assert envelope["message_id"] == str(row["id"])
    assert envelope["version"] == 1
    assert envelope["trace_id"] == "a" * 32
    assert envelope["aggregate_id"] == EVENT_ID
    assert envelope["type"] == CAPACITY
    assert_valid_catalog_envelope(envelope)


@pytest.mark.asyncio
async def test_version_se_deriva_del_sufijo():
    store, publisher = FakeRelayStore(), FakePublisher()
    store.add("catalog.event.published.v2", {"x": 1})

    await _relay(store, publisher).run_once()

    assert publisher.published[0].version == 2


@pytest.mark.asyncio
async def test_trace_id_nulo_se_genera_de_32_hex():
    store, publisher = FakeRelayStore(), FakePublisher()
    store.add(CAPACITY, ALL_SAMPLES[CAPACITY](), trace_id=None)

    await _relay(store, publisher).run_once()

    trace_id = publisher.published[0].trace_id
    assert len(trace_id) == 32 and int(trace_id, 16) >= 0


@pytest.mark.asyncio
async def test_corta_en_la_primera_falla_registra_intento_y_conserva_el_orden():
    store, publisher = FakeRelayStore(), FakePublisher(fail_times=1)
    store.add(CAPACITY, ALL_SAMPLES[CAPACITY]())
    store.add(CAPACITY, ALL_SAMPLES[CAPACITY]())
    relay = _relay(store, publisher)

    assert await relay.run_once() == 0
    assert store.row(1)["attempts"] == 1 and "caído" in store.row(1)["last_error"]
    assert store.row(1)["published_at"] is None
    assert store.row(2)["attempts"] == 0 and store.row(2)["published_at"] is None

    assert await relay.run_once() == 2
    assert [m.message_id for m in publisher.published] == [str(r["id"]) for r in store.rows]


@pytest.mark.asyncio
async def test_no_ruteable_deja_la_fila_pendiente_con_unroutable_y_warning(caplog):
    store, publisher = FakeRelayStore(), FakePublisher(unroutable_types={PUBLISHED})
    row = store.add(PUBLISHED, ALL_SAMPLES[PUBLISHED]())

    with caplog.at_level(logging.WARNING, logger="catalog.outbox"):
        assert await _relay(store, publisher).run_once() == 0

    assert row["published_at"] is None and row["attempts"] == 1
    assert "UNROUTABLE" in row["last_error"]
    assert any(
        r.levelno == logging.WARNING and str(row["id"]) in r.getMessage() and PUBLISHED in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.asyncio
async def test_no_publica_el_seq_siguiente_mientras_el_anterior_es_no_ruteable():
    store, publisher = FakeRelayStore(), FakePublisher(unroutable_types={PUBLISHED})
    first = store.add(PUBLISHED, ALL_SAMPLES[PUBLISHED]())
    second = store.add(CAPACITY, ALL_SAMPLES[CAPACITY]())
    relay = _relay(store, publisher)

    assert await relay.run_once() == 0
    assert publisher.published == []
    assert first["published_at"] is None and second["published_at"] is None and second["attempts"] == 0

    publisher.unroutable_types.clear()  # la cola aparece
    assert await relay.run_once() == 2
    assert first["published_at"] is not None and second["published_at"] is not None


@pytest.mark.asyncio
async def test_run_forever_sondea_y_se_detiene():
    store, publisher = FakeRelayStore(), FakePublisher()
    relay = _relay(store, publisher)
    stop = asyncio.Event()
    task = asyncio.create_task(relay.run_forever(stop, interval=0.02))
    store.add(CAPACITY, ALL_SAMPLES[CAPACITY]())
    for _ in range(50):
        if publisher.published:
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(task, timeout=2)
    assert len(publisher.published) == 1

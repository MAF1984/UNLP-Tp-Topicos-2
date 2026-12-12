"""Capa anticorrupción de los eventos de Catalog (design D2, D6): mapeo al vocabulario de Ticketing."""

import copy
import uuid
from datetime import datetime

import pytest

from tests.shared.catalog_event_samples import (
    ALL_SAMPLES,
    EVENT_ID,
    GENERAL_SECTION_ID,
    NUMBERED_SECTION_ID,
    OCCURRED_AT,
    envelope_for,
    seat_id,
)

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY = "catalog.section.capacity_changed.v1"


def parse(envelope):
    from ticketing_app.application.catalog_contract import parse_catalog_event

    return parse_catalog_event(envelope)


def test_published_se_mapea_al_vocabulario_de_ticketing():
    """
    GIVEN el ejemplo compartido de published (NUMBERED de 3 asientos y GENERAL de 500)
    WHEN se parsea
    THEN section_type -> type, price_cents -> price_minor, los asientos conservan id, fila y número,
         y la sección GENERAL aporta su capacidad
    """
    from ticketing_app.application.catalog_contract import PublishedEvent

    event = parse(envelope_for(PUBLISHED))

    assert isinstance(event, PublishedEvent)
    assert event.event_id == uuid.UUID(EVENT_ID)
    assert event.occurred_at == datetime.fromisoformat(OCCURRED_AT)
    platea, campo = event.sections
    assert (platea.section_id, platea.type, platea.price_minor, platea.currency) == (
        uuid.UUID(NUMBERED_SECTION_ID), "NUMBERED", 150000, "ARS")
    assert [(s.seat_id, s.row, s.number) for s in platea.seats] == [(uuid.UUID(seat_id(n)), "A", n) for n in (1, 2, 3)]
    assert platea.capacity is None
    assert (campo.section_id, campo.type, campo.price_minor, campo.capacity) == (
        uuid.UUID(GENERAL_SECTION_ID), "GENERAL", 80000, 500)
    assert campo.seats == ()


def test_los_campos_desconocidos_se_ignoran():
    envelope = envelope_for(PUBLISHED)
    envelope["payload"]["campo_nuevo"] = {"x": 1}
    envelope["payload"]["sections"][0]["otro"] = True
    envelope["payload"]["sections"][0]["seats"][0]["color"] = "rojo"
    envelope["extra"] = 1

    assert len(parse(envelope).sections) == 2


def test_cancelled_updated_y_capacity_changed():
    from ticketing_app.application.catalog_contract import CancelledEvent, CapacityChangedEvent, UpdatedEvent

    cancelled = parse(envelope_for(CANCELLED))
    assert isinstance(cancelled, CancelledEvent) and cancelled.event_id == uuid.UUID(EVENT_ID)
    assert cancelled.occurred_at == datetime.fromisoformat(OCCURRED_AT)
    assert isinstance(parse(envelope_for(UPDATED)), UpdatedEvent)
    changed = parse(envelope_for(CAPACITY))
    assert isinstance(changed, CapacityChangedEvent)
    assert (changed.event_id, changed.section_id, changed.new_capacity) == (
        uuid.UUID(EVENT_ID), uuid.UUID(GENERAL_SECTION_ID), 650)


def _without(envelope, *path):
    mutated = copy.deepcopy(envelope)
    node = mutated
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    return mutated


@pytest.mark.parametrize(
    "envelope",
    [
        _without(envelope_for(PUBLISHED), "payload", "sections"),
        _without(envelope_for(PUBLISHED), "payload", "event_id"),
        _without(envelope_for(PUBLISHED), "payload", "sections", 0, "price_cents"),
        _without(envelope_for(PUBLISHED), "payload", "sections", 0, "seats"),
        _without(envelope_for(PUBLISHED), "payload", "sections", 0, "seats", 0, "number"),
        _without(envelope_for(PUBLISHED), "payload", "sections", 1, "capacity"),
        _without(envelope_for(CANCELLED), "payload", "event_id"),
        _without(envelope_for(CAPACITY), "payload", "new_capacity"),
        _without(envelope_for(CAPACITY), "payload", "section_id"),
        _without(envelope_for(PUBLISHED), "occurred_at"),
    ],
)
def test_un_payload_incompleto_lanza_invalid_catalog_event(envelope):
    from ticketing_app.application.catalog_contract import InvalidCatalogEvent

    with pytest.raises(InvalidCatalogEvent):
        parse(envelope)


def test_valores_invalidos_lanzan_invalid_catalog_event():
    from ticketing_app.application.catalog_contract import InvalidCatalogEvent

    bad_type = envelope_for(PUBLISHED)
    bad_type["payload"]["sections"][0]["section_type"] = "VIP"
    bad_uuid = envelope_for(CANCELLED)
    bad_uuid["payload"]["event_id"] = "no-es-un-uuid"
    naive_date = envelope_for(CANCELLED, occurred_at="2026-12-01T12:00:00")
    for envelope in (bad_type, bad_uuid, naive_date):
        with pytest.raises(InvalidCatalogEvent):
            parse(envelope)


def test_un_tipo_desconocido_lanza_invalid_catalog_event():
    from ticketing_app.application.catalog_contract import InvalidCatalogEvent

    with pytest.raises(InvalidCatalogEvent):
        parse(envelope_for(UPDATED) | {"type": "catalog.event.otra_cosa.v1"})


@pytest.mark.parametrize("event_type", sorted(ALL_SAMPLES))
def test_todos_los_ejemplos_compartidos_se_parsean(event_type):
    assert parse(envelope_for(event_type)).occurred_at.tzinfo is not None

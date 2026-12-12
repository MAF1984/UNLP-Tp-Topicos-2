"""Contrato de los eventos de Catalog (spec catalog-event-relay): lo reutilizan los tests del productor y del consumidor."""

import copy

import pytest
from tests.shared.catalog_event_contract import (
    MAX_ENVELOPE_BYTES,
    assert_payload_size,
    assert_valid_catalog_envelope,
    assert_valid_catalog_payload,
)
from tests.shared.catalog_event_samples import (
    ALL_SAMPLES,
    cancelled_payload,
    capacity_changed_payload,
    envelope_for,
    max_published_payload,
    published_payload,
    updated_payload,
)

PUBLISHED = "catalog.event.published.v1"
CANCELLED = "catalog.event.cancelled.v1"
UPDATED = "catalog.event.updated.v1"
CAPACITY = "catalog.section.capacity_changed.v1"


@pytest.mark.parametrize("event_type", sorted(ALL_SAMPLES))
def test_every_sample_is_a_valid_envelope_and_payload(event_type):
    envelope = envelope_for(event_type)
    assert_valid_catalog_envelope(envelope)
    assert_valid_catalog_payload(event_type, envelope["payload"])


def test_published_requires_the_enriched_fields_and_seats_for_numbered_sections():
    payload = published_payload()
    numbered = next(s for s in payload["sections"] if s["section_type"] == "NUMBERED")
    general = next(s for s in payload["sections"] if s["section_type"] == "GENERAL")
    assert len(numbered["seats"]) == 3 and "seats" not in general
    assert payload["status"] == "PUBLISHED"
    assert len(payload["participants"]) == 2


@pytest.mark.parametrize(
    ("event_type", "factory", "missing"),
    [
        (PUBLISHED, published_payload, "owner_id"),
        (PUBLISHED, published_payload, "title"),
        (PUBLISHED, published_payload, "participants"),
        (PUBLISHED, published_payload, "starts_at"),
        (PUBLISHED, published_payload, "sections"),
        (PUBLISHED, published_payload, "description"),
        (PUBLISHED, published_payload, "venue_city"),
        (UPDATED, updated_payload, "description"),
        (UPDATED, updated_payload, "venue_city"),
        (CANCELLED, cancelled_payload, "status"),
        (CANCELLED, cancelled_payload, "previous_status"),
        (UPDATED, updated_payload, "changed_fields"),
        (CAPACITY, capacity_changed_payload, "new_capacity"),
    ],
)
def test_missing_required_field_is_rejected_naming_the_field(event_type, factory, missing):
    payload = factory()
    del payload[missing]
    with pytest.raises(AssertionError, match=missing):
        assert_valid_catalog_payload(event_type, payload)


def test_numbered_section_without_seats_is_rejected():
    payload = published_payload()
    numbered = next(s for s in payload["sections"] if s["section_type"] == "NUMBERED")
    del numbered["seats"]
    with pytest.raises(AssertionError, match="seats"):
        assert_valid_catalog_payload(PUBLISHED, payload)


def test_general_section_with_seats_is_rejected():
    payload = published_payload()
    general = next(s for s in payload["sections"] if s["section_type"] == "GENERAL")
    general["seats"] = []
    with pytest.raises(AssertionError, match="seats"):
        assert_valid_catalog_payload(PUBLISHED, payload)


def test_wrong_status_is_rejected():
    payload = cancelled_payload()
    payload["status"] = "PUBLISHED"
    with pytest.raises(AssertionError, match="status"):
        assert_valid_catalog_payload(CANCELLED, payload)


def test_naive_starts_at_is_rejected():
    payload = published_payload()
    payload["starts_at"] = "2027-01-01T20:00:00"
    with pytest.raises(AssertionError, match="starts_at"):
        assert_valid_catalog_payload(PUBLISHED, payload)


def test_unknown_extra_fields_are_ignored():
    """Evolución aditiva de v1: el consumidor ignora lo que no conoce."""
    payload = copy.deepcopy(published_payload())
    payload["campo_futuro"] = {"x": 1}
    payload["sections"][0]["otro_campo_futuro"] = True
    assert_valid_catalog_payload(PUBLISHED, payload)


def test_unknown_event_type_is_rejected():
    with pytest.raises(AssertionError, match="catalog.event.deleted.v1"):
        assert_valid_catalog_payload("catalog.event.deleted.v1", {})


def test_envelope_must_have_the_seven_fields():
    envelope = envelope_for(PUBLISHED)
    del envelope["trace_id"]
    with pytest.raises(AssertionError):
        assert_valid_catalog_envelope(envelope)


def test_max_layout_payload_stays_under_the_size_ceiling():
    """4 secciones NUMBERED de 5000 asientos: < 2 MiB serializado en JSON compacto (design D3)."""
    envelope = envelope_for(PUBLISHED, max_published_payload())
    assert sum(len(s["seats"]) for s in envelope["payload"]["sections"]) == 20_000
    size = assert_payload_size(envelope)
    assert 1_000_000 < size < MAX_ENVELOPE_BYTES


def test_size_ceiling_fails_when_the_payload_grows_by_one_mebibyte():
    envelope = envelope_for(PUBLISHED, max_published_payload())
    envelope["payload"]["relleno"] = "x" * (1024 * 1024)
    with pytest.raises(AssertionError, match="MiB"):
        assert_payload_size(envelope)


@pytest.mark.parametrize(("event_type", "factory"), [(PUBLISHED, published_payload), (UPDATED, updated_payload)])
def test_description_and_venue_city_are_part_of_published_and_updated(event_type, factory):
    payload = factory()
    assert payload["description"] and payload["venue_city"] == "La Plata"
    assert_valid_catalog_payload(event_type, payload)


@pytest.mark.parametrize(("event_type", "factory"), [(PUBLISHED, published_payload), (UPDATED, updated_payload)])
def test_an_empty_description_is_valid_but_an_empty_venue_city_is_not(event_type, factory):
    payload = factory()
    payload["description"] = ""  # Catalog admite eventos sin descripción
    assert_valid_catalog_payload(event_type, payload)
    payload["venue_city"] = ""
    with pytest.raises(AssertionError, match="venue_city"):
        assert_valid_catalog_payload(event_type, payload)


def test_cancelled_does_not_carry_the_new_fields():
    payload = cancelled_payload()
    assert "description" not in payload and "venue_city" not in payload
    assert_valid_catalog_payload(CANCELLED, payload)

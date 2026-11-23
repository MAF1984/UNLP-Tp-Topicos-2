"""Tarea 5.6: siembra del inventario con el evento de ejemplo de D3."""

import pytest

from tests.support_ticketing import make_event, only_ticketing, scalar

pytestmark = only_ticketing


@pytest.mark.asyncio
async def test_siembra_el_inventario_del_evento_y_es_idempotente(engine):
    """
    GIVEN el mensaje catalog.event.published.v1 con 3 asientos y una zona de 500
    WHEN se siembra dos veces
    THEN quedan 2 secciones, 3 asientos y la zona con capacity = available = 500, sin duplicados
    """
    from app.infrastructure.adapters.catalog_seed_fake import seed_catalog_event

    event = make_event(seats=("A1", "A2", "A3"), zones={"GA": 500})
    await seed_catalog_event(engine, event.message)
    await seed_catalog_event(engine, event.message)

    assert await scalar(engine, "SELECT count(*) FROM inventory_section WHERE event_id = :e", e=event.event_id) == 2
    assert await scalar(engine, "SELECT count(*) FROM seat") == 3
    assert await scalar(engine, "SELECT capacity || '/' || available FROM zone_inventory") == "500/500"
    assert await scalar(engine, "SELECT price_minor FROM inventory_section WHERE type = 'GENERAL'") == 80000

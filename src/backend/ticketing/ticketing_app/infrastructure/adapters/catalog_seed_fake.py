"""Siembra del inventario local desde `catalog.event.published.v1` (D3). Adaptador fake para tests y desarrollo.

El consumidor real lo entrega el integrante de Catalog; mientras tanto este adaptador carga el mismo mensaje en
las tablas locales (secciones, asientos y cupos de zona). Es idempotente: sembrar dos veces no duplica filas.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def seed_catalog_event(engine: AsyncEngine, message: dict) -> None:
    payload = message["payload"]
    event_id, currency = payload["event_id"], payload["currency"]
    async with engine.begin() as conn:
        for section in payload["sections"]:
            await conn.execute(
                text(
                    "INSERT INTO inventory_section (section_id, event_id, type, price_minor, currency) "
                    "VALUES (:s, :e, :t, :p, :c) ON CONFLICT (section_id) DO NOTHING"
                ),
                {"s": section["section_id"], "e": event_id, "t": section["type"], "p": section["price_minor"], "c": currency},
            )
            if section["type"] == "NUMBERED":
                for seat in section["seats"]:
                    await conn.execute(
                        text(
                            "INSERT INTO seat (seat_id, section_id, row, number) VALUES (:id, :s, :r, :n) "
                            "ON CONFLICT (seat_id) DO NOTHING"
                        ),
                        {"id": seat["seat_id"], "s": section["section_id"], "r": seat["row"], "n": seat["number"]},
                    )
            else:  # la sección GENERAL es una zona: zone_id = section_id (D4)
                await conn.execute(
                    text(
                        "INSERT INTO zone_inventory (zone_id, capacity, available) VALUES (:z, :c, :c) "
                        "ON CONFLICT (zone_id) DO NOTHING"
                    ),
                    {"z": section["section_id"], "c": section["capacity"]},
                )

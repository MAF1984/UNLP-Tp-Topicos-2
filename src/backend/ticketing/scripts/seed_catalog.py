"""Siembra el inventario local con el evento de ejemplo de D3 (o con otro JSON).

Uso (dentro de Docker):
    docker compose run --rm ticketing python -m scripts.seed_catalog [ruta/al/mensaje.json]
Usa DATABASE_URL (rol ticketing_svc) y requiere las migraciones aplicadas (`alembic upgrade head`).
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from ticketing_app.infrastructure.adapters.catalog_seed_fake import seed_catalog_event

DEFAULT_SAMPLE = Path(__file__).with_name("catalog_event_sample.json")


async def main(message: dict) -> None:
    engine = create_async_engine(
        os.environ["DATABASE_URL"], connect_args={"server_settings": {"search_path": "ticketing"}}
    )
    try:
        await seed_catalog_event(engine, message)
    finally:
        await engine.dispose()
    sections = message["payload"]["sections"]
    print(f"Sembrado el evento {message['payload']['event_id']}: {len(sections)} secciones")


if __name__ == "__main__":
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SAMPLE
    asyncio.run(main(json.loads(source.read_text(encoding="utf-8"))))

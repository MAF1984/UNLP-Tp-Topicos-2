"""Tarea 6.5: la idempotencia no depende de Redis (ADR 002: PostgreSQL es la fuente de verdad)."""

import ast
import uuid

import pytest

from tests.shared.pg_harness import service_root
from tests.ticketing.support_ticketing import hold_payload, make_event, post_hold, seed_event

SERVICE_ROOT = service_root("ticketing")


CACHE_PACKAGE = "ticketing_app/infrastructure/cache/"  # caché de lectura de la disponibilidad (ADR 004)


def _imports(path):
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_solo_el_adaptador_de_cache_de_lectura_importa_redis():
    """
    GIVEN el código de Ticketing (ticketing_app/)
    WHEN se analizan sus imports
    THEN ninguno importa redis (ni aioredis) salvo el paquete de la caché de lectura: la idempotencia vive en PostgreSQL
    """
    offenders = []
    for path in sorted((SERVICE_ROOT / "ticketing_app").rglob("*.py")):
        relative = str(path.relative_to(SERVICE_ROOT))
        if relative.startswith(CACHE_PACKAGE):
            continue
        if any(n.split(".")[0] in {"redis", "aioredis"} for n in _imports(path)):
            offenders.append(relative)
    assert offenders == []


def test_el_camino_de_compra_no_importa_la_cache():
    """
    GIVEN los módulos de holds, órdenes, idempotencia y los adaptadores PostgreSQL de la compra
    WHEN se analizan sus imports
    THEN ninguno depende de la caché de lectura (ADR 004, regla 1: la compra nunca lee de caché)
    """
    purchase = [
        "application/hold_service.py", "application/order_service.py", "application/idempotency.py",
        "application/expiration_service.py", "application/payment_events_handler.py",
        "infrastructure/api/idempotency.py", "infrastructure/api/routes/holds.py", "infrastructure/api/routes/orders.py",
    ]
    offenders = []
    for name in purchase:
        path = SERVICE_ROOT / "ticketing_app" / name
        if any(".cache" in n or "cache_" in n or n.endswith("read_through") for n in _imports(path)):
            offenders.append(name)
    assert offenders == []


@pytest.mark.asyncio
async def test_el_servicio_arranca_y_deduplica_sin_variables_de_redis(monkeypatch, client, engine):
    """
    GIVEN un entorno sin ninguna variable REDIS_*
    WHEN se crea la app y se envía dos veces POST /holds con la misma clave
    THEN la segunda respuesta es el replay almacenado en PostgreSQL y /health no menciona Redis
    """
    for name in ("REDIS_HOST", "REDIS_PORT", "REDIS_URL", "REDIS_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    event = await seed_event(engine, make_event(seats=("A1",)))
    key = str(uuid.uuid4())

    first = await post_hold(client, hold_payload(event, seats=("A1",)), key)
    second = await post_hold(client, hold_payload(event, seats=("A1",)), key)

    assert first.status_code == 201 and (second.status_code, second.json()) == (201, first.json())
    assert "redis" not in (await client.get("/health")).text.lower()

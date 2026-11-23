"""Tarea 6.5: la idempotencia no depende de Redis (ADR 002: PostgreSQL es la fuente de verdad)."""

import ast
import uuid
from pathlib import Path

import pytest

from tests.support_ticketing import hold_payload, make_event, only_ticketing, post_hold, seed_event

pytestmark = only_ticketing

SERVICE_ROOT = Path(__file__).resolve().parent.parent


def test_ningun_modulo_del_servicio_importa_redis():
    """
    GIVEN el código de Ticketing (main.py y app/)
    WHEN se analizan sus imports
    THEN ninguno importa redis (ni aioredis)
    """
    offenders = []
    for path in [SERVICE_ROOT / "main.py", *sorted((SERVICE_ROOT / "app").rglob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(n.split(".")[0] in {"redis", "aioredis"} for n in names):
                offenders.append(str(path.relative_to(SERVICE_ROOT)))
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

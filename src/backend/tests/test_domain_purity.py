"""Tarea 3.7: ningún módulo de domain/ importa frameworks ni infraestructura."""

from pathlib import Path

import pytest

import app.domain
from tests.domain_purity import forbidden_imports, scan_package
from tests.support_ticketing import only_ticketing

pytestmark = only_ticketing


def test_el_dominio_real_no_importa_frameworks():
    """
    GIVEN todos los módulos de app/domain
    WHEN se analizan sus imports
    THEN ninguno importa fastapi, sqlalchemy, sqlmodel, httpx, redis ni aio_pika
    """
    assert scan_package(Path(app.domain.__file__).parent) == {}


@pytest.mark.parametrize(
    "source",
    [
        "import fastapi",
        "from fastapi import FastAPI",
        "from sqlalchemy.orm import Session",
        "import sqlmodel",
        "import httpx as h",
        "import redis.asyncio",
        "from aio_pika import connect",
    ],
)
def test_el_chequeo_detecta_cada_import_prohibido(source):
    """
    GIVEN código con un import prohibido
    WHEN se analiza
    THEN el chequeo lo detecta (el test no pasaría en vacío)
    """
    assert forbidden_imports(source)


def test_el_chequeo_falla_si_se_agrega_un_import_prohibido_de_prueba(tmp_path):
    """
    GIVEN una copia del dominio con un import prohibido agregado a propósito
    WHEN se escanea el paquete
    THEN reporta el archivo y el módulo prohibido; el código limpio no se reporta
    """
    (tmp_path / "limpio.py").write_text("from dataclasses import dataclass\n", encoding="utf-8")
    (tmp_path / "sucio.py").write_text("import sqlalchemy\n", encoding="utf-8")
    assert scan_package(tmp_path) == {"sucio.py": {"sqlalchemy"}}

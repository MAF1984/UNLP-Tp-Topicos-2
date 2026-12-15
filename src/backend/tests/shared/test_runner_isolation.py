"""El `test-runner` no usa la base ni las bases lógicas de Redis de la aplicación (spec local-environment)."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
ENV = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["test-runner"]["environment"]


@pytest.mark.parametrize("name", [n for n in ENV if n.endswith("DATABASE_URL") or n.endswith("DATABASE_MIGRATION_URL")])
def test_las_urls_de_base_apuntan_a_la_base_de_pruebas(name):
    assert ENV[name].rsplit("/", 1)[1] == "ticketera_test"


@pytest.mark.parametrize("name", ["CACHE_REDIS_URL", "WR_REDIS_URL"])
def test_redis_usa_una_base_logica_propia(name):
    assert ENV[name].rsplit("/", 1)[1] == "15"

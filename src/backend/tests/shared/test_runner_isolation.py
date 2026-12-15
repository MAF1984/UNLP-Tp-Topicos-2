"""El `test-runner` no usa la base ni las bases lógicas de Redis de la aplicación (spec local-environment)."""

from pathlib import Path

import pytest
import yaml

from shared.isolation import redirect_to_test_database

ROOT = Path(__file__).resolve().parents[4]
ENV = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["test-runner"]["environment"]


def test_el_test_runner_pide_la_base_de_pruebas():
    assert ENV["TEST_DATABASE_NAME"] == "ticketera_test"


def test_todas_las_urls_de_base_pasan_a_la_base_de_pruebas():
    environ = {name: str(value) for name, value in ENV.items()}
    redirect_to_test_database(environ)
    urls = [v for k, v in environ.items() if k.endswith(("DATABASE_URL", "DATABASE_MIGRATION_URL"))]
    assert urls and all(url.endswith("/ticketera_test") for url in urls)


def test_sin_la_variable_no_se_toca_ninguna_url():
    environ = {"DATABASE_URL": "postgresql+asyncpg://host:5432/ticketera_db"}
    redirect_to_test_database(environ)
    assert environ == {"DATABASE_URL": "postgresql+asyncpg://host:5432/ticketera_db"}


@pytest.mark.parametrize("name", ["CACHE_REDIS_URL", "WR_REDIS_URL"])
def test_redis_usa_una_base_logica_propia(name):
    assert ENV[name].rsplit("/", 1)[1] == "15"

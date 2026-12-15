"""El `test-runner` no usa la base ni las bases lógicas de Redis de la aplicación (spec local-environment)."""

import re
from pathlib import Path

import pytest
import yaml

from shared.isolation import build_database_urls

ROOT = Path(__file__).resolve().parents[4]
ENV = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["test-runner"]["environment"]
_URLS = (
    "DATABASE_URL",
    "DATABASE_MIGRATION_URL",
    "CATALOG_DATABASE_URL",
    "CATALOG_DATABASE_MIGRATION_URL",
    "RECO_DATABASE_URL",
    "RECO_DATABASE_MIGRATION_URL",
)


def _runner_environ() -> dict[str, str]:
    """El entorno del `test-runner` sin `.env`: cada `${VAR:-valor}` toma su valor por defecto."""
    return {name: re.sub(r"\$\{\w+:-([^}]*)\}", r"\1", str(value)) for name, value in ENV.items()}


def test_el_test_runner_pide_la_base_de_pruebas():
    assert ENV["TEST_DATABASE_NAME"] == "ticketera_test"


def test_compose_no_define_urls_de_la_aplicacion_para_el_test_runner():
    assert not set(_URLS) & set(ENV)


def test_arma_todas_las_urls_contra_la_base_de_pruebas():
    environ = _runner_environ()
    build_database_urls(environ)
    assert all(environ[name].endswith("@postgres:5432/ticketera_test") for name in _URLS)
    assert environ["CATALOG_DATABASE_URL"].startswith("postgresql+asyncpg://catalog_svc:catalog_svc_pass@")
    assert environ["DATABASE_URL"].startswith("postgresql+asyncpg://identity_svc:identity_svc_pass@")
    assert environ["RECO_DATABASE_URL"].startswith("postgresql+asyncpg://reco_svc:reco_svc_pass@")
    assert environ["DATABASE_MIGRATION_URL"].startswith("postgresql+asyncpg://admin:secret_password@")


def test_respeta_las_claves_que_vienen_del_env():
    environ = {**_runner_environ(), "RECO_DB_PASSWORD": "otra"}
    build_database_urls(environ)
    assert environ["RECO_DATABASE_URL"].startswith("postgresql+asyncpg://reco_svc:otra@")


def test_sin_la_variable_no_se_toca_ninguna_url():
    environ = {"DATABASE_URL": "postgresql+asyncpg://host:5432/ticketera_db"}
    build_database_urls(environ)
    assert environ == {"DATABASE_URL": "postgresql+asyncpg://host:5432/ticketera_db"}


@pytest.mark.parametrize("name", ["CACHE_REDIS_URL", "WR_REDIS_URL"])
def test_redis_usa_una_base_logica_propia(name):
    assert ENV[name].rsplit("/", 1)[1] == "15"

"""Infraestructura de caché (spec cache-infrastructure): instancia dedicada, configuración y contratos de arquitectura."""

import os
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
SERVICES = COMPOSE["services"]


def _option(tokens: list[str], name: str) -> str:
    return tokens[tokens.index(name) + 1]


def test_redis_cache_es_un_servicio_dedicado_con_evicion_lru_y_sin_persistencia():
    cache = SERVICES["redis-cache"]
    tokens = cache["command"]
    assert isinstance(tokens, list) and cache["image"].startswith("redis:")
    assert _option(tokens, "--maxmemory-policy") == "allkeys-lru" and _option(tokens, "--maxmemory")
    assert _option(tokens, "--appendonly") == "no" and _option(tokens, "--save") == ""
    assert "ports" not in cache  # sin puerto publicado en el host
    assert "volumes" not in cache  # sin persistencia: ningún dato cacheado es fuente de verdad
    assert cache["healthcheck"]["test"][-1] == "ping"
    assert SERVICES["redis"].get("volumes")  # el Redis de estado sigue siendo otra instancia


@pytest.mark.parametrize("service", ["catalog", "ticketing"])
def test_catalog_y_ticketing_reciben_la_configuracion_de_cache(service):
    env = SERVICES[service]["environment"]
    assert "redis://redis-cache:6379/0" in env["CACHE_REDIS_URL"]  # con valor por defecto sobreescribible
    assert "CACHE_ENABLED" in env
    assert "redis-cache" in SERVICES[service]["depends_on"]


def test_el_test_runner_alcanza_la_cache():
    runner = SERVICES["test-runner"]
    assert runner["environment"]["CACHE_REDIS_URL"].startswith("redis://redis-cache:6379/")
    assert "redis-cache" in runner["depends_on"]


def _pyproject():
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


@pytest.mark.parametrize(
    "source",
    ["catalog_app.domain", "catalog_app.application", "ticketing_app.domain", "ticketing_app.application"],
)
def test_import_linter_prohibe_redis_en_dominio_y_aplicacion(source):
    contracts = _pyproject()["tool"]["importlinter"]["contracts"]
    contract = next(c for c in contracts if c.get("source_modules") == [source])
    assert "redis" in contract["forbidden_modules"], f"{source} no prohíbe `redis`"


@pytest.mark.parametrize("service", ["catalog", "ticketing"])
def test_el_servicio_declara_la_dependencia_redis(service):
    requirements = (ROOT / "src" / "backend" / service / "requirements.txt").read_text().splitlines()
    assert any(line.strip().lower().startswith("redis") for line in requirements)


def _cache_url() -> str:
    url = os.getenv("CACHE_REDIS_URL")
    if not url:
        if os.getenv("REQUIRE_INTEGRATION") == "1":
            pytest.fail("CACHE_REDIS_URL no está definida en el test-runner")
        pytest.skip("Requiere el Redis de caché (CACHE_REDIS_URL); se ejecuta en el contenedor de Compose")
    return url


@pytest.mark.integration
@pytest.mark.asyncio
async def test_la_instancia_de_cache_esta_configurada_y_es_distinta_de_la_de_estado():
    import redis.asyncio as redis

    cache = redis.from_url(_cache_url())
    state = redis.Redis(host=os.getenv("REDIS_HOST", "redis"), port=int(os.getenv("REDIS_PORT", "6379")))
    try:
        policy = await cache.config_get("maxmemory-policy")
        memory = await cache.config_get("maxmemory")
        appendonly = await cache.config_get("appendonly")
        save = await cache.config_get("save")
        assert policy["maxmemory-policy"] == "allkeys-lru"
        assert int(memory["maxmemory"]) > 0
        assert appendonly["appendonly"] == "no" and save["save"] == ""
        assert (await cache.info("server"))["run_id"] != (await state.info("server"))["run_id"]
    finally:
        await cache.aclose()
        await state.aclose()

"""La clave de admin por defecto de los recorridos coincide con la del bootstrap de Compose (spec local-environment)."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
# `${VAR:-valor}` -> valor
DEFAULT = re.search(r":-(.*)}", COMPOSE["services"]["identity"]["environment"]["BOOTSTRAP_ADMIN_PASSWORD"]).group(1)


@pytest.mark.parametrize(
    ("path", "pattern"),
    [
        ("scripts/e2e_refund.sh", r"BOOTSTRAP_ADMIN_PASSWORD:-([^}]+)}"),
        ("src/backend/e2e/refund_flow.py", r'"BOOTSTRAP_ADMIN_PASSWORD", "([^"]+)"'),
        ("src/backend/e2e/checkout_flow.py", r'"BOOTSTRAP_ADMIN_PASSWORD", "([^"]+)"'),
        ("bruno/03-refunds/environments/local.bru", r"adminPassword: (\S+)"),
        ("bruno/01-auth-gateway/environments/local.bru", r"adminPassword: (\S+)"),
    ],
)
def test_la_clave_de_admin_por_defecto_es_la_de_compose(path, pattern):
    assert re.findall(pattern, (ROOT / path).read_text()) == [DEFAULT]

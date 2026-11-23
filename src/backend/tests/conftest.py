import os
import socket

import pytest


def _postgres_reachable() -> bool:
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = int(os.getenv("POSTGRES_PORT", "5432"))
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def pytest_collection_modifyitems(config, items):
    require_integration = os.getenv("REQUIRE_INTEGRATION", "0") == "1"
    if require_integration or _postgres_reachable():
        return
    skip_marker = pytest.mark.skip(
        reason="PostgreSQL no disponible en local (fijar REQUIRE_INTEGRATION=1 para exigir)"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip_marker)

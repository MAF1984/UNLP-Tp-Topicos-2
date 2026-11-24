"""Chequeo de pureza del dominio (tarea 3.7): imports prohibidos en `domain/`."""

import ast
from pathlib import Path

FORBIDDEN = {"fastapi", "sqlalchemy", "sqlmodel", "httpx", "redis", "aio_pika"}


def forbidden_imports(source: str) -> set[str]:
    """Módulos prohibidos (raíz) importados por el código fuente dado."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found & FORBIDDEN


def scan_package(directory: Path) -> dict[str, set[str]]:
    """Archivo -> imports prohibidos, solo los que tienen alguno."""
    result = {}
    for path in sorted(directory.rglob("*.py")):
        bad = forbidden_imports(path.read_text(encoding="utf-8"))
        if bad:
            result[str(path.relative_to(directory))] = bad
    return result

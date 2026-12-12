"""Rutas servidas vs. rutas documentadas (sin importar ningún paquete `app`: lo usan los tres servicios)."""

import re
from pathlib import Path

import yaml

BACKEND = Path(__file__).resolve().parents[2]
INFRA = {"/health", "/metrics", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
METHODS = {"get", "post", "put", "patch", "delete"}


def norm(path: str) -> str:
    return re.sub(r"\{[^}:]+(:[^}]+)?\}", "{}", path)


def served(app) -> set[tuple[str, str]]:
    """Rutas y métodos que la app realmente sirve (el esquema que FastAPI genera de sus routers)."""
    return {(norm(path), method) for path, item in app.openapi()["paths"].items() if path not in INFRA
            for method in item if method in METHODS}


def spec_path(service: str) -> Path:
    """En el repo cada contrato vive en docs/api/<servicio>.openapi.yaml; dentro de la imagen del servicio, en /app/openapi.yaml."""
    candidates = (
        BACKEND.parent.parent / "docs" / "api" / f"{service}.openapi.yaml",
        BACKEND / "openapi.yaml",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"no se encontró el contrato OpenAPI de {service}")


def documented(service: str) -> set[tuple[str, str]]:
    spec = yaml.safe_load(spec_path(service).read_text(encoding="utf-8"))
    return {(norm(path), method) for path, item in spec["paths"].items() if path not in INFRA
            for method in item if method in METHODS}

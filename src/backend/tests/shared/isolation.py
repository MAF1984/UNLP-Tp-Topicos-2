"""Aísla la suite de la base de la aplicación (change 17)."""

from collections.abc import MutableMapping

# (prefijo de la variable, rol del servicio, variable con su clave, clave de desarrollo por defecto)
_SERVICES = (
    ("", "identity_svc", "IDENTITY_DB_PASSWORD", "identity_svc_pass"),
    ("CATALOG_", "catalog_svc", "CATALOG_DB_PASSWORD", "catalog_svc_pass"),
    ("RECO_", "reco_svc", "RECO_DB_PASSWORD", "reco_svc_pass"),
)


def build_database_urls(environ: MutableMapping[str, str]) -> None:
    """Con `TEST_DATABASE_NAME` (la fija el `test-runner`), arma las URL contra esa base; en CI no hace nada."""
    name = environ.get("TEST_DATABASE_NAME")
    if not name:
        return
    server = f"{environ['POSTGRES_HOST']}:{environ['POSTGRES_PORT']}/{name}"
    admin = f"{environ['POSTGRES_USER']}:{environ['POSTGRES_PASSWORD']}"
    for prefix, role, password_var, default in _SERVICES:
        password = environ.get(password_var) or default
        environ[f"{prefix}DATABASE_URL"] = f"postgresql+asyncpg://{role}:{password}@{server}"
        environ[f"{prefix}DATABASE_MIGRATION_URL"] = f"postgresql+asyncpg://{admin}@{server}"

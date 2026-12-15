"""Aísla la suite de la base de la aplicación (change 17)."""

from collections.abc import MutableMapping

_URL_SUFFIXES = ("DATABASE_URL", "DATABASE_MIGRATION_URL")


def redirect_to_test_database(environ: MutableMapping[str, str]) -> None:
    """Con `TEST_DATABASE_NAME` (la fija el `test-runner`), cambia la base de todas las URL; en CI no hace nada."""
    name = environ.get("TEST_DATABASE_NAME")
    if not name:
        return
    for key in [k for k in environ if k.endswith(_URL_SUFFIXES)]:
        environ[key] = f"{environ[key].rsplit('/', 1)[0]}/{name}"

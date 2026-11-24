"""Alembic de ticketing crea su propio esquema y guarda la tabla de versiones en él (ADR 001)."""

from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.shared.pg_harness import migrate_into_fresh_database, service_root


def test_migrar_una_base_vacia_crea_el_esquema_y_la_version_vive_en_el():
    """
    GIVEN una base de datos nueva sin ningún esquema
    WHEN se ejecuta alembic upgrade head del servicio (sin que nadie cree el esquema antes)
    THEN existe el esquema ticketing y su alembic_version tiene la última revisión
    """
    version, schema_exists = migrate_into_fresh_database("ticketing")

    root = service_root("ticketing")
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    assert schema_exists and version == ScriptDirectory.from_config(cfg).get_current_head()

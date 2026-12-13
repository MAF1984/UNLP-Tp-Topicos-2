"""Índice de texto de catalog.events para la búsqueda multicriterio (design D2, expand-only).

- `pg_trgm` y `unaccent` viven en el schema `catalog`: el rol de runtime `catalog_svc` no tiene acceso a `public`.
- Configuración `catalog.search_es`: stemmer español precedido por `unaccent` ("música" y "musica" coinciden).
- `search_vector` (título A, participantes B, categoría y sede C, descripción D) y `search_participants`, mantenidos por
  un trigger en la misma transacción que el alta o la edición del evento.
- El downgrade quita índices, trigger, columnas, función y configuración, pero NO desinstala las extensiones.

Revision ID: 0003_event_search
Revises: 0002_outbox_relay_columns
Create Date: 2026-12-12
"""

from alembic import op

revision = "0003_event_search"
down_revision = "0002_outbox_relay_columns"
branch_labels = None
depends_on = None

_EXTENSIONS = ("pg_trgm", "unaccent")


def _ensure_extension_in_catalog(name: str) -> None:
    op.execute(
        f"""
        DO $$
        DECLARE current_schema_name text;
        BEGIN
            SELECT n.nspname INTO current_schema_name
            FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = '{name}';
            IF current_schema_name IS NULL THEN
                CREATE EXTENSION {name} SCHEMA catalog;
            ELSIF current_schema_name <> 'catalog' THEN
                ALTER EXTENSION {name} SET SCHEMA catalog;
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    for extension in _EXTENSIONS:
        _ensure_extension_in_catalog(extension)

    op.execute("CREATE TEXT SEARCH CONFIGURATION catalog.search_es (COPY = pg_catalog.spanish)")
    op.execute(
        "ALTER TEXT SEARCH CONFIGURATION catalog.search_es "
        "ALTER MAPPING FOR hword, hword_part, word WITH catalog.unaccent, spanish_stem"
    )
    # `unaccent` es STABLE: este envoltorio inmutable permite usarla en índices de expresión.
    op.execute(
        """
        CREATE FUNCTION catalog.f_unaccent(text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        AS $$ SELECT catalog.unaccent('catalog.unaccent'::regdictionary, $1) $$
        """
    )

    op.execute("ALTER TABLE catalog.events ADD COLUMN search_vector tsvector")
    op.execute("ALTER TABLE catalog.events ADD COLUMN search_participants text NOT NULL DEFAULT ''")

    op.execute(
        """
        CREATE FUNCTION catalog.events_search_refresh() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            names text;
        BEGIN
            IF jsonb_typeof(NEW.participants) = 'array' THEN
                SELECT coalesce(string_agg(p ->> 'name', ' '), '') INTO names
                FROM jsonb_array_elements(NEW.participants) AS p;
            ELSE
                names := '';
            END IF;
            NEW.search_participants := catalog.f_unaccent(lower(names));
            NEW.search_vector :=
                setweight(to_tsvector('catalog.search_es', coalesce(NEW.title, '')), 'A')
                || setweight(to_tsvector('catalog.search_es', names), 'B')
                || setweight(
                    to_tsvector(
                        'catalog.search_es',
                        coalesce(NEW.category, '') || ' ' || coalesce(NEW.venue_name, '') || ' '
                        || coalesce(NEW.venue_city, '')
                    ),
                    'C'
                )
                || setweight(to_tsvector('catalog.search_es', coalesce(NEW.description, '')), 'D');
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_catalog_events_search
        BEFORE INSERT OR UPDATE OF title, description, category, venue_name, venue_city, participants
        ON catalog.events
        FOR EACH ROW EXECUTE FUNCTION catalog.events_search_refresh()
        """
    )
    # backfill: nombrar las columnas en el SET dispara el trigger sobre las filas existentes
    op.execute("UPDATE catalog.events SET title = title, participants = participants")

    op.execute("CREATE INDEX ix_catalog_events_search_vector ON catalog.events USING gin (search_vector)")
    op.execute(
        "CREATE INDEX ix_catalog_events_title_trgm ON catalog.events "
        "USING gin (catalog.f_unaccent(lower(title)) catalog.gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_catalog_events_participants_trgm ON catalog.events "
        "USING gin (search_participants catalog.gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS catalog.ix_catalog_events_participants_trgm")
    op.execute("DROP INDEX IF EXISTS catalog.ix_catalog_events_title_trgm")
    op.execute("DROP INDEX IF EXISTS catalog.ix_catalog_events_search_vector")
    op.execute("DROP TRIGGER IF EXISTS trg_catalog_events_search ON catalog.events")
    op.execute("DROP FUNCTION IF EXISTS catalog.events_search_refresh()")
    op.execute("ALTER TABLE catalog.events DROP COLUMN IF EXISTS search_participants")
    op.execute("ALTER TABLE catalog.events DROP COLUMN IF EXISTS search_vector")
    op.execute("DROP FUNCTION IF EXISTS catalog.f_unaccent(text)")
    op.execute("DROP TEXT SEARCH CONFIGURATION IF EXISTS catalog.search_es")
    # pg_trgm y unaccent se conservan: son extensiones compartidas del servidor

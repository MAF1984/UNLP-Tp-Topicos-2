# Design

## Context

- `test-runner` apunta `CATALOG_*`, `RECO_*` y `DATABASE_URL` a `ticketera_db`, la base de la aplicación. `test_catalog_postgres_integration.py` hace `alembic downgrade base` sobre ella y `catalog/conftest.py` borra `catalog.outbox`.
- Ticketing y Payments ya usan `ticketera_test` (`tests/shared/pg_harness.py`).
- Con el stack levantado, el relay y el consumidor de Catalog comparten base y `redis-cache` con las pruebas: publican los eventos de prueba e invalidan claves que la prueba espera encontrar.
- `events.py` arma las opciones con `DEFAULT_CITIES`/`DEFAULT_CATEGORIES` más los eventos de la página actual.

## Goals / Non-Goals

**Goals:** aislar la suite sin cambiar código de los servicios; filtros completos sin cambiar la API.

**Non-Goals:** aislar los scripts E2E; endpoint de facetas; cambios en el CI (usa una base efímera).

## Decisions

1. **Aislar por configuración.** `test-runner` declara `TEST_DATABASE_NAME=ticketera_test`, con la que `tests/conftest.py` cambia la base de todas las URL, y `CACHE_REDIS_URL`/`WR_REDIS_URL` usan la base lógica 15. Un fixture de sesión crea `ticketera_test` si falta y aplica las migraciones de Identity, Catalog y Recommendation.
   - Alternativa: reescribir cada URL en Compose. Descartada: repite las claves de desarrollo en líneas nuevas y SonarCloud las marca.
   - Alternativa: detener los servicios antes de probar. Descartada: no evita el borrado de datos.
   - Alternativa: otro proyecto Compose. Descartada: los `container_name` fijos chocan.
2. **Opciones de filtro desde la web.** La Home pide `GET /events` sin filtros con `page_size=100` y recorre las páginas hasta un máximo de 10; si falla, degrada a lo actual.
   - Alternativa: `GET /events/facets` en Catalog. Es más eficiente, pero suma endpoint, contrato OpenAPI y ruta en el Gateway.
3. **Credencial por defecto única.** Se alinean los tres archivos con Compose y un test estático impide que vuelvan a divergir.

## Risks / Trade-offs

- [Alguna migración o permiso supone `ticketera_db` (p. ej. el esquema `reco` lo crea `init-db`)] → el fixture crea esquema y permisos; se verifica sobre volumen nuevo y ya usado.
- [Redis de sesiones queda compartido] → la suite del frontend y las pruebas actuales no lo vacían.
- [Una consulta más por visita a la Home, y más de 1000 eventos quedarían sin contar] → la sirve la caché de lectura de Catalog; suficiente para el alcance del TP.

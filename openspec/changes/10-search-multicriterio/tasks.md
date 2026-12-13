# Tasks

Todo se ejecuta y verifica dentro de Docker (`docker compose --profile test run --rm test-runner ...`). Cada grupo escribe primero los tests en rojo (TDD) y los confirma fallando antes de implementar. Antes de cada commit se corre `ruff`, `lint-imports` y la suite sin filtrar la salida, para que un fallo corte la cadena. Los tests de integración que escriben en la base compartida con el stack de desarrollo cambian el estado del evento con SQL directo y no pasan por el outbox, para no competir con el relay de desarrollo.

## 1. Base de datos e índice de texto

- [x] 1.1 Test de migración en rojo (`test_catalog_postgres_integration.py`): `upgrade head` instala `pg_trgm` y `unaccent`, crea la configuración `catalog.search_es`, la función `catalog.f_unaccent` (inmutable), las columnas `search_vector` y `search_participants`, el trigger y los tres índices, rellena las filas existentes, y `downgrade` los quita sin desinstalar las extensiones; luego escribir `alembic/versions/0003_event_search.py` y verificar en verde, incluido el reupgrade.
- [x] 1.2 Tests en rojo del trigger (alta y edición de título, descripción, categoría, sede y participantes recalculan `search_vector` y `search_participants`; editar un campo no indexado no los cambia; "música" y "musica" producen el mismo vector; un título pesa más que la misma palabra en la descripción); implementar el trigger y verificar en verde.
- [x] 1.3 Revisar el ADR 006 (rev. 3: búsqueda en Catalog detrás de `SearchPort`, modelo de índice, pesos, filtros, caché y consistencia inmediata) dejando explícito **por qué la búsqueda queda en Catalog y no en un servicio Search aparte, y por qué pagina por página y no por cursor**; verificar que enlaza D1, D2, D3 y D5 de este design y que su criterio de verificación sigue valiendo.

## 2. Núcleo de la búsqueda (puerto y adaptador PostgreSQL)

- [x] 2.1 Tests unitarios en rojo de `EventSearchService` con un fake de `SearchPort` (normaliza `q`: minúsculas, espacios colapsados, máximo 100 caracteres; rechaza `from` > `to` y `min_price_cents` > `max_price_cents` con `ValidationError`; orden por defecto `relevance` con `q` y `date` sin `q`); implementar `application/search.py` y verificar en verde.
- [x] 2.2 Tests de integración PostgreSQL en rojo del adaptador (`PostgresEventSearch`): título por encima de descripción, acentos y plurales, participante, typo "Festival de Jaz", texto sin relación devuelve vacío, solo `PUBLISHED` vigentes (borrador, cancelado y finalizado excluidos), filtros de categoría, ciudad, fechas, precio (al menos una sección), organizador y participante, filtros combinados con texto, orden por fecha, paginación con `total` y `price_from_cents`; implementar `infrastructure/db/search.py` y verificar en verde.
- [x] 2.3 Test de latencia en rojo con 2.000 eventos publicados (alta con `generate_series`): 200 búsquedas de texto con filtros combinados con p95 menor a 500 ms y el plan de la consulta usa el índice GIN (`EXPLAIN`); ajustar la consulta o el umbral de trigramas si hace falta y verificar en verde.

## 3. API y contrato de Catalog

- [ ] 3.1 Tests de API en rojo de `GET /events/search` (forma `{items, total, page, page_size}` con `price_from_cents` y `score`, 422 `VALIDATION_ERROR` para `q` largo, fechas e importes invertidos, `page`, `page_size`, `sort` y `organizer` inválidos, y que `/events/search` no se interprete como `{event_id}`); implementar la ruta antes de `/{event_id}`, los esquemas y la dependencia, y verificar en verde.
- [ ] 3.2 Actualizar `docs/api/catalog.openapi.yaml` (ruta, parámetros, respuesta, errores y `X-Cache`); verificar con `test_openapi_contract.py`, `test_contract_routes.py` y `openapi-spec-validator`.

## 4. Caché de los resultados

- [ ] 4.1 Tests de API en rojo con la caché en memoria (`MISS` y luego `HIT` con el mismo cuerpo, texto equivalente comparte entrada, parámetros distintos no, los 422 no se guardan, `BYPASS` con la caché caída o desactivada, TTL base de 30 s); implementar la clave en `cache_keys.py`, la carga con sesión propia en `ReadServices` y el uso de `ReadThrough` con el nombre de caché `event_search`, y verificar en verde.
- [ ] 4.2 Tests de integración en rojo con PostgreSQL, RabbitMQ y `redis-cache` (patrón del change 07): un evento publicado aparece y uno cancelado desaparece de la búsqueda en menos de 5 s tras su evento, `updated` cambia el resultado, `capacity_changed` conserva `HIT`; verificar en verde y documentar en el README cómo ver `X-Cache` en la búsqueda con un `curl` que corra tal cual.

## 5. Gateway

- [ ] 5.1 Tests en rojo de la tabla de rutas del Gateway (`GET /events/search` pública hacia `catalog` y declarada antes de `/events/{event_id}`; el detalle, las secciones y los asientos siguen en `catalog`; `X-Cache` llega sin cambios); agregar la fila en `route_table.py` y verificar en verde junto con la suite del Gateway.

## 6. Verificación de integración

- [ ] 6.1 Ejecutar `ruff`, `lint-imports`, los 4 `openapi-spec-validator` y la suite completa con cobertura sin filtrar la salida; verificar que todo está en verde y que la cobertura del código nuevo cumple el umbral del proyecto.
- [ ] 6.2 Prueba de punta a punta con el stack arriba: recrear `catalog` y `gateway`, buscar por el Gateway con texto, un typo y filtros combinados y verificar `X-Cache` (`MISS` y luego `HIT`), medir p95 y hit ratio de una ráfaga acotada, y correr `scripts/e2e_checkout.sh` para confirmar que los 5 recorridos y la verificación de seguridad siguen pasando; registrar los números en el PR.

## Workflow follow-up

- Abrir el PR hacia `Development` con código y tests en verde, enlazando el issue #23 (el issue se cierra a mano: el default del repo es `main`).
- Archivar el change tras la aprobación del revisor IA y del humano, y verificar el resultado archivado.

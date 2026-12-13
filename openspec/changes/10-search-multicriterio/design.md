# Design — 10-search-multicriterio

## Context

Ver `proposal.md` (Why). Estado verificado en el código de `Development`:

- **Listado actual.** `GET /events` (`list_public_events`) filtra con igualdad exacta por `category` y `city` (comparación en minúsculas), exige `PUBLISHED` y `ends_at >= now`, ordena por `(starts_at, id)` y pagina con `page` y `page_size`. No hay índices de texto en `catalog.events` (solo `ix_catalog_events_status_starts_id` y `ix_catalog_events_owner_id`).
- **Modelo.** `catalog.events` guarda `title`, `description`, `category`, `venue_name`, `venue_city`, `starts_at`, `ends_at`, `owner_id`, `status` y `participants` (JSONB, lista de `{name, role}`). Los precios viven en `catalog.inventory_sections.price_cents` (varias secciones por evento); un evento `PUBLISHED` no permite cambiar precios ni layout, solo la capacidad de las secciones `GENERAL`.
- **Base.** PostgreSQL 16 (`postgres:16-alpine`, con contrib: `pg_trgm` 1.6 disponible, `unaccent` disponible sin instalar). La migración de Catalog corre con el rol administrador (`CATALOG_DATABASE_MIGRATION_URL`).
- **Caché del change 07.** `ReadThrough` con single-flight y `X-Cache`; las lecturas públicas cargan con su propia sesión (`ReadServices`); los listados usan la clave `catalog:list:{ns}:...` con la versión de namespace `catalog:list:ns`, que suben los eventos `published`, `updated` y `cancelled` (no `capacity_changed`). El ADR 004 incluye "resultados de búsqueda" en esa misma política (30 s, versión de namespace).
- **ADR 006** describe una búsqueda con un servicio Search aparte, una proyección `event_search` alimentada por eventos, filtros por tipo, organizador, participante y fecha, y paginación por cursor. El plan del change 10 (documento de Mariano) la acota a "Catalog FTS" con texto, categoría, ciudad, fechas y precio, y la integra con la caché. Este design reconcilia ambos y deja ese ajuste registrado en el ADR 006 (rev. 3).
- **Gateway.** La tabla de rutas hace match por orden de declaración: `/events/mine` ya se declara antes de `/events/{event_id}` por la misma razón que `/events/search`. En Catalog, el router define `/{event_id}` con `UUID`, así que `/search` debe registrarse antes.

## Goals / Non-Goals

**Goals:**
- Buscar eventos publicados por texto con relevancia, tolerancia a typos y filtros combinables, con p95 menor a 500 ms (ADR 012) y resultados frescos (≤ 5 s con caché).
- Reutilizar la infraestructura existente: PostgreSQL, la caché y la invalidación del 07, sin servicios ni contenedores nuevos.
- Dejar un puerto (`SearchPort`) para poder reemplazar PostgreSQL por OpenSearch sin tocar al servicio ni a la API.

**Non-Goals:**
- Un servicio Search aparte con proyección por eventos, OpenSearch, facetas, autocompletado y señales de popularidad.
- La UI de búsqueda en ByteTicket (change 13) y la búsqueda sobre borradores (`/events/mine`).
- Idiomas distintos del español (con otro idioma la búsqueda degrada a coincidencia por raíz del español y por trigramas).

## Decisions

### D1. La búsqueda vive en Catalog, detrás de un puerto

| Alternativa | Evaluación |
|---|---|
| **A. Dentro de Catalog sobre `catalog.events` (elegida)** | Catalog ya es dueño de todos los datos buscables; el índice se actualiza en la misma transacción del evento (consistencia inmediata, sin lag ni reindex ni proyección que pueda divergir); cero infraestructura nueva; coincide con el plan del change 10. El `SearchPort` conserva la salida a OpenSearch. |
| B. Servicio Search con proyección `event_search` por eventos (ADR 006 original) | Agrega un servicio, una base, un consumidor idempotente, un reindex y un lag de hasta 5 s para un catálogo que cabe en una tabla. Se reserva para cuando el volumen o las facetas lo justifiquen (ADR 006, "OpenSearch como evolución"). |
| C. `ILIKE` sobre `title` | Sin relevancia ni typos y con escaneo secuencial; ya descartada en el ADR 006. |

### D2. Modelo de índice: columnas mantenidas por un trigger

Una migración nueva (`0003`, expand-only):

- `CREATE EXTENSION IF NOT EXISTS pg_trgm` y `unaccent` (el rol de migración es administrador; ambas son extensiones de confianza desde PostgreSQL 13).
- Configuración de búsqueda `catalog.search_es`: copia de `pg_catalog.spanish` con `unaccent` antes del stemmer, de modo que "música" y "musica" coinciden.
- Función `catalog.f_unaccent(text)` marcada `IMMUTABLE` (envoltorio de `unaccent`, que es `STABLE`), necesaria para usar `unaccent` en índices de expresión.
- Columnas nuevas en `catalog.events`: `search_vector tsvector` (título peso A, participantes B, categoría y sede C, descripción D) y `search_participants text` (nombres de los participantes sin acentos y en minúsculas).
- Trigger `BEFORE INSERT OR UPDATE OF title, description, category, venue_name, venue_city, participants` que recalcula ambas columnas.
- Índices: GIN sobre `search_vector`, GIN de trigramas sobre `catalog.f_unaccent(lower(title))` y GIN de trigramas sobre `search_participants`.
- Backfill de las filas existentes dentro de la migración. `downgrade` quita índices, trigger, columnas, función y configuración; **no** desinstala las extensiones, que son compartidas.

**Por qué un trigger y no una columna generada:** una columna `GENERATED` exige expresiones inmutables y no admite agregar los nombres de un arreglo JSONB ni usar `unaccent`; un trigger mantiene el índice en la misma transacción, que es lo que da la consistencia inmediata. El costo es una función más que mantener, acotada y cubierta por tests de migración.

### D3. Consulta y relevancia

`PostgresEventSearch.search` arma una sola consulta parametrizada (sin concatenar texto del usuario):

- **Condiciones fijas:** `status = 'PUBLISHED'` y `ends_at >= :now`.
- **Texto (`q` normalizado: minúsculas, espacios colapsados, máximo 100 caracteres):** `search_vector @@ websearch_to_tsquery('catalog.search_es', :q)` **o** similitud de palabra por trigramas con el título (`word_similarity`, umbral inicial 0.5, a calibrar con los tests de typos).
- **Puntaje:** `ts_rank_cd` con pesos `{D: 0.1, C: 0.2, B: 0.4, A: 1.0}` más una fracción de la similitud del título; el orden por relevancia pone primero las coincidencias de texto completo (`@@`) y después las aproximadas, y desempata por `starts_at` e `id`.
- **Filtros:** `category` y `city` en minúsculas (igual que `GET /events`); `from` y `to` sobre `starts_at` (inclusivos); `organizer` por `owner_id`; `participant` por similitud sobre `search_participants`; precio con `EXISTS` sobre `catalog.inventory_sections` (al menos una sección dentro del rango).
- **Precio mostrado:** `price_from_cents` es el mínimo de `price_cents` de las secciones del evento, calculado con una subconsulta correlacionada (el índice único de secciones cubre la búsqueda por `event_id`).
- **Total y página:** `count(*) OVER()` en la misma consulta, con `OFFSET`/`LIMIT`.

**Alternativa descartada:** desnormalizar el precio en `catalog.events` al publicar. Los precios son inmutables una vez publicado el evento, pero la subconsulta es barata a esta escala y evita una segunda fuente de verdad.

### D4. Puerto y capas (arquitectura hexagonal)

`application/search.py` define `SearchCriteria` (parámetros ya normalizados), `SearchHit`, `SearchPage` y el puerto `SearchPort`; `EventSearchService` valida las reglas que cruzan campos (`from` ≤ `to`, `min` ≤ `max`) con el `ValidationError` existente (HTTP 422, `VALIDATION_ERROR`) y delega en el puerto. El adaptador PostgreSQL vive en `infrastructure/db/search.py`. Los límites simples (`page`, `page_size`, `sort`, UUID, largo de `q`) los valida FastAPI y el manejador existente los devuelve como `VALIDATION_ERROR`. El dominio no importa nada de infraestructura.

### D5. Contrato de la API

`GET /events/search` con `q`, `category`, `city`, `from`, `to`, `min_price_cents`, `max_price_cents`, `organizer`, `participant`, `sort` (`relevance` | `date`), `page` y `page_size`. Respuesta `{items, total, page, page_size}`; cada elemento es un `EventResponse` más `price_from_cents` y, cuando hay `q`, `score`. Con `q` el orden por defecto es `relevance`; sin `q` (o con `sort=date`) se ordena por `(starts_at, id)`. La ruta se registra antes de `/{event_id}`.

**Paginación por `page`/`page_size` y no por cursor** (ADR 006 decía cursor): mantiene el contrato de `GET /events`, simplifica la clave de caché y alcanza para el catálogo de esta etapa; el `OFFSET` profundo es una limitación aceptada (ver Riesgos).

### D6. Caché de resultados

`GET /events/search` usa `ReadThrough` con las mismas reglas del listado: clave `catalog:search:{ns}:{hash}:{page}:{page_size}`, donde `ns` es la versión del namespace de listados (`catalog:list:ns`) y `hash` es el SHA-256 de los parámetros canónicos (texto en minúsculas y con espacios colapsados, fechas en UTC, `sort` resuelto). TTL base 30 s más la gracia de 30 s, `X-Cache`, métricas con el nombre de caché `event_search` y carga con sesión propia (`ReadServices`). Como comparte el namespace, `published`, `updated` y `cancelled` invalidan también las búsquedas sin código nuevo en el consumidor; `capacity_changed` no. La cardinalidad de claves la acotan el límite de 100 caracteres de `q`, el TTL y la evicción LRU de `redis-cache`. Los 422 no se guardan.

### D7. Gateway, contrato y docs

`route_table.py` agrega `GET /events/search` (pública, upstream `catalog`) antes de `GET /events/{event_id}`. `docs/api/catalog.openapi.yaml` documenta la ruta, los parámetros, los errores y `X-Cache`. El ADR 006 pasa a rev. 3 (búsqueda en Catalog, filtros, pesos, paginación, caché y consistencia inmediata, con el puerto como evolución); el README suma una sección de operación.

## Diagramas

**Búsqueda con caché**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente / Web
    participant GW as Gateway
    participant API as Catalog API
    participant RT as ReadThrough
    participant R as redis-cache
    participant DB as PostgreSQL

    C->>GW: GET /events/search?q=jaz&city=La Plata
    GW->>API: GET /events/search (público, sin JWT)
    API->>API: valida y normaliza parámetros (422 si no cumplen)
    API->>R: GET catalog:list:ns
    API->>RT: get(catalog:search:{ns}:{hash}:{page})
    alt HIT
        RT->>R: GET entrada
        R-->>RT: cuerpo JSON
    else MISS
        RT->>DB: tsvector @@ tsquery OR word_similarity, filtros, rank, OFFSET
        DB-->>RT: filas + total
        RT->>R: SET (TTL 30 s)
    else Redis caído o breaker abierto
        RT->>DB: misma consulta (BYPASS)
    end
    API-->>GW: 200 + X-Cache
    GW-->>C: 200 (X-Cache sin cambios)
```

**Un cambio del evento llega a la búsqueda**

```mermaid
sequenceDiagram
    autonumber
    participant O as Owner
    participant API as Catalog API
    participant DB as PostgreSQL
    participant RL as Relay (outbox)
    participant MQ as RabbitMQ
    participant INV as catalog.cache-invalidation
    participant R as redis-cache

    O->>API: PATCH /events/{id} (título)
    API->>DB: UPDATE evento + trigger recalcula search_vector + INSERT outbox (misma tx)
    API-->>O: 200
    Note over DB: sin caché, la búsqueda siguiente ya ve el cambio
    RL->>MQ: catalog.event.updated.v1
    MQ->>INV: mensaje
    INV->>R: INCR catalog:list:ns (deja obsoletas las búsquedas)
    Note over R: la búsqueda siguiente es MISS y trae el título nuevo (≤ 5 s)
```

## Risks / Trade-offs

- **[Relevancia y typos dependen de umbrales]** → los pesos y el umbral de trigramas se calibran con tests de ranking y de typos (título sobre descripción, "Jaz", texto sin relación) y quedan en constantes con nombre.
- **[Falsos positivos de trigramas]** → las coincidencias aproximadas van después de las de texto completo y el umbral se calibra con el caso "texto sin relación" que debe devolver cero.
- **[`OFFSET` profundo]** → `page_size` ≤ 100 y el catálogo es acotado; si crece, se pasa a paginación por cursor (cambio compatible detrás del mismo puerto).
- **[Cardinalidad de claves por texto libre]** → `q` ≤ 100 caracteres, normalización, TTL de 30 s y LRU; el costo en memoria se observa con las métricas de la caché.
- **[Extensiones y permisos]** → la migración requiere crear extensiones: en Compose y CI el rol de migración es administrador y la imagen incluye contrib; en un servicio de base administrado hay que habilitarlas antes.
- **[`unaccent` y los índices de expresión]** → si cambian las reglas de `unaccent` hay que reindexar; la función `f_unaccent` y los índices se recrean en la migración de bajada y subida.
- **[Trigger sobre cada alta o edición]** → costo despreciable (un evento por operación) y cubierto por tests; un error en el trigger rompería escrituras, por eso la migración se prueba con `upgrade`, `downgrade` y reupgrade contra una base real.
- **[Desvío respecto del ADR 006]** → se documenta en el ADR 006 rev. 3; el puerto y el contrato `GET /events/search` se mantienen para volver al diseño de servicio aparte si hiciera falta.

## Migration Plan

1. Aplicar la migración `0003` (extensiones, configuración, columnas, trigger, índices y backfill). Es expand-only: el código anterior sigue funcionando.
2. Desplegar Catalog con el endpoint y el puerto; Gateway con la ruta pública.
3. **Rollback:** quitar la ruta del Gateway y desplegar la versión anterior de Catalog; si hace falta, `alembic downgrade` quita los índices y las columnas sin tocar las extensiones. Con `CACHE_ENABLED=false` la búsqueda responde igual desde PostgreSQL.

## Decisiones confirmadas

Las decisiones que estaban abiertas se confirmaron con Julián:

1. **Ubicación:** la búsqueda vive en Catalog detrás de `SearchPort` (D1), no en un servicio Search aparte con proyección. Motivo (a dejar escrito en el ADR 006 rev. 3): Catalog ya es dueño de todos los datos buscables, el índice se actualiza en la misma transacción (consistencia inmediata, sin lag ni reindex ni divergencia) y no suma servicios, bases ni consumidores; el puerto conserva la salida a OpenSearch.
2. **Filtros:** además de los de Mariano (texto, categoría, ciudad, fechas, precio) se incluyen `organizer` y `participant` del ADR 006.
3. **Paginación por página** (`page` y `page_size`) y no por cursor (D5). Motivo (a dejar escrito en el ADR 006 rev. 3): mantiene el contrato de `GET /events`, simplifica la clave de caché y alcanza para el catálogo de esta etapa; el cursor queda como evolución compatible detrás del mismo puerto si el `OFFSET` profundo se vuelve un problema.
4. **Precio:** un evento cumple el rango si al menos una sección lo cumple; los parámetros van en centavos (`*_cents`) y cada resultado informa `price_from_cents`.
5. **Orden por defecto:** relevancia si hay `q` y fecha si no.
6. **Pesos y umbrales:** título 1.0, participantes 0.4, categoría y sede 0.2, descripción 0.1; umbral de trigramas 0.5 (a calibrar con los tests).
7. **Límite de `q`:** 100 caracteres.
8. **Idioma:** solo español.
9. **Downgrade:** no desinstala `pg_trgm` ni `unaccent`.
10. **Nombre del change:** `10-search-multicriterio`, como en el documento de Mariano.
11. **UI:** fuera de alcance (change 13).

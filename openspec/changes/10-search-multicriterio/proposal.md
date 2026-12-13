# Proposal

## Why

Hoy el catálogo solo se puede recorrer con `GET /events`, que filtra por categoría y ciudad con igualdad exacta y ordena por fecha: no hay búsqueda por texto, ni relevancia, ni tolerancia a errores de tipeo ("Festival de Jaz" no encuentra nada), ni filtros por rango de fechas o de precio. El enunciado pide buscar eventos por varios criterios con ordenamiento por relevancia y el ADR 006 ubica esa capacidad en la Etapa III con PostgreSQL Full-Text Search, sin sumar infraestructura.

Las piezas de apoyo ya existen: PostgreSQL 16 (con `pg_trgm` disponible), la caché de lectura del change 07 (listados con TTL de 30 s y una versión de namespace que invalidan los eventos de Catalog) y el contrato de eventos del ADR 014. Falta el índice de texto y el endpoint.

## What Changes

- **Endpoint público** `GET /events/search` en Catalog: texto libre (`q`), categoría, ciudad, rango de fechas (`from`, `to`), rango de precios (`min_price_cents`, `max_price_cents`), organizador y participante, ordenable por `relevance` o `date`, con la misma paginación (`page`, `page_size`) que `GET /events`. Solo devuelve eventos `PUBLISHED` vigentes, igual que el listado público.
- **Índices de texto en `catalog.events`** (migración expand-only y reversible): un `tsvector` con pesos (título A, participantes B, categoría y sede C, descripción D) sobre una configuración `spanish` sin acentos, mantenido por la base en cada alta o edición, con índice GIN, más índices de trigramas (`pg_trgm`) para tolerar typos. El índice se actualiza en la misma transacción que el cambio del evento.
- **Relevancia**: `ts_rank_cd` con pesos combinado con la similitud de trigramas del título; una coincidencia en el título rankea por encima de una en la descripción y un typo de una letra igual encuentra el evento.
- **Puerto de búsqueda** (`SearchPort`, ADR 006): PostgreSQL FTS es el primer adaptador; OpenSearch quedaría como un segundo adaptador sin tocar al servicio ni a la API.
- **Caché de resultados** con la infraestructura del 07 (`ReadThrough`, `X-Cache`, métricas, degradación sin 5xx): TTL de 30 s y clave con la versión del namespace de listados, de modo que `published`, `updated` y `cancelled` invalidan también las búsquedas. `capacity_changed` no las toca (no afecta a los resultados).
- **Gateway**: ruta pública `GET /events/search` hacia Catalog, declarada antes de `/events/{event_id}`.
- **Contratos y docs**: `docs/api/catalog.openapi.yaml`, ADR 006 rev. 3 (la búsqueda vive en Catalog en esta etapa, con el puerto como punto de evolución) y README de operación.
- **Fuera de alcance**: UI de búsqueda en ByteTicket (change 13), servicio Search aparte con proyección por eventos, OpenSearch, señales de popularidad (`ticketing.order.paid.v1`) y búsqueda dentro de `GET /events/mine`.

## Capabilities

### New Capabilities
- `catalog-event-search`: búsqueda multicriterio de eventos publicados por texto con relevancia y tolerancia a typos, filtros combinables, orden, paginación y validación de parámetros.
- `catalog-search-cache`: caché de los resultados de búsqueda (TTL, clave con versión de namespace, invalidación por los eventos de Catalog, `X-Cache` y degradación sin 5xx).

### Modified Capabilities
- `gateway-rbac`: la tabla declarativa de rutas incorpora `GET /events/search` como pública hacia Catalog, sin alterar las rutas que comparten el prefijo `/events/{event_id}`.

## Impact

- **Código**: `src/backend/catalog/` (migración `0003`, modelo, puerto y adaptador de búsqueda, servicio, ruta, esquemas, claves de caché); `src/backend/gateway/` (`route_table.py`); sin cambios en Ticketing ni en el contrato de los eventos.
- **Base de datos**: extensiones `pg_trgm` y `unaccent`, una configuración de búsqueda de texto, una columna, un trigger y tres índices sobre `catalog.events`. La migración corre con el rol administrador y es reversible (no desinstala las extensiones, que son compartidas).
- **Contratos y docs**: `docs/api/catalog.openapi.yaml`, ADR 006 rev. 3 (el ADR 006 vigente describe un servicio Search separado con proyección; se documenta la simplificación), README.
- **Operación**: ningún servicio ni contenedor nuevo. Con la caché apagada (`CACHE_ENABLED=false`) la búsqueda responde igual desde PostgreSQL.
- **Bounded contexts**: Catalog es dueño del dato y de la búsqueda; no hay lecturas cruzadas con Ticketing ni cambios de esquema fuera de `catalog`.

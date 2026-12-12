# Proposal

## Why

El portal es de lectura intensiva y hoy cada visita al detalle de un evento, al listado público o a la disponibilidad golpea PostgreSQL. El ADR 004 (Etapa II) define una estrategia de caché multicapa con invalidación por eventos de dominio, pero nada de eso existe: no hay una instancia de caché, ningún servicio cachea y el único Redis del Compose guarda sesiones y estado.

El change 06 dejó lo que faltaba para invalidar: Catalog publica `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1` y `catalog.section.capacity_changed.v1` con un contrato estable (ADR 014), y Ticketing ya consume los mismos eventos y proyecta `event_sale`. Con eso la caché puede invalidarse de forma reactiva, con el TTL solo como red de seguridad, y no hace falta esperar a que venza para ver un evento cancelado.

## What Changes

- **Redis de caché dedicado** en Compose (`redis-cache`, `maxmemory` y `allkeys-lru`, sin persistencia), distinto del Redis de sesiones y estado, con `CACHE_ENABLED` para apagarlo y volver a PostgreSQL sin tocar código.
- **Caché look-aside en Catalog** para las lecturas públicas: detalle de evento `PUBLISHED` (TTL 60 s con jitter), listados públicos (TTL 30 s, clave con versión de namespace) y la grilla de asientos de cada sección de un evento `PUBLISHED` (TTL 10 min: el layout es inmutable una vez publicado). Solo se cachea lo que no depende de quién pregunta: borradores, `/events/mine` y errores no pasan por la caché compartida.
- **Invalidación reactiva en Catalog**: consumidor con cola propia (`catalog.cache-invalidation`, bindings `catalog.event.#` y `catalog.section.#`, esperas por intento y DLQ como el patrón existente). `published`, `updated` y `cancelled` borran el detalle y suben la versión del namespace de listados; `capacity_changed` borra el detalle; solo `cancelled` invalida además las grillas de asientos del evento. Una lectura que empezó antes de la invalidación no puede dejar un valor viejo en caché.
- **Caché de la disponibilidad informativa de Ticketing** (`GET /events/{id}/availability`, con y sin `include=seats`) con TTL de 5 s. La proyección de eventos de Catalog que Ticketing ya hace borra la entrada al aplicar `published`, `cancelled` y `capacity_changed`; los cambios por holds se reflejan por TTL.
- **Protección contra stampede y degradación**: single-flight por clave, `stale-while-revalidate` con ventana de gracia y jitter de TTL; con Redis caído o lento las lecturas caen a PostgreSQL con circuit breaker y límite de concurrencia, sin errores 5xx.
- **El camino de compra nunca lee de caché**: se verifica con tests y las respuestas de holds y órdenes llevan `Cache-Control: no-store` (el listado de órdenes ya lleva `private, no-store`).
- **Observabilidad**: cabecera de diagnóstico `X-Cache` (`HIT`, `MISS`, `STALE`, `BYPASS`) y métricas Prometheus de aciertos, fallos, invalidaciones y estado del breaker en el stack del ADR 013.
- **ADR**: se revisa el ADR 004 (rev. 3: dónde vive la caché, claves, invalidación y degradación) y se agrega una nota al ADR 014 (nuevo consumidor de los eventos de Catalog).
- **Fuera de alcance** (ver `design.md`): CDN y purga por surrogate key, imágenes, SSE para eventos calientes, precalentamiento, caché in-process de datos de referencia y búsqueda (ADR 006).

## Capabilities

### New Capabilities
- `cache-infrastructure`: instancia de caché dedicada y reglas transversales de las lecturas cacheadas (degradación sin 5xx, protección contra stampede, TTL con jitter, cabecera `X-Cache` y métricas).
- `catalog-read-cache`: caché look-aside del detalle de evento `PUBLISHED`, de los listados públicos y de la grilla de asientos de Catalog, y qué lecturas no se cachean.
- `catalog-cache-invalidation`: consumo idempotente de los eventos de Catalog para invalidar el detalle y el namespace de listados, con reintento, DLQ y TTL como red de seguridad.

### Modified Capabilities
- `ticketing-availability`: la disponibilidad deja de calcularse siempre en la consulta (puede tener hasta 5 s de antigüedad) y se invalida al proyectar eventos de Catalog.
- `ticketing-holds`: las respuestas de holds llevan `Cache-Control: no-store` y la creación de holds no usa la caché.
- `ticketing-orders-idempotency`: las respuestas de creación y consulta de órdenes llevan `Cache-Control` de no almacenamiento.

## Impact

- **Código**: `src/backend/catalog/` (puerto de caché, lógica look-aside, adaptador Redis, consumidor de invalidación, topología, lecturas de eventos y listados); `src/backend/ticketing/` (puerto y adaptador de caché, `AvailabilityService`, `CatalogEventsHandler`, cabeceras de compra); `docker-compose.yml` (servicio `redis-cache`, variables `CACHE_*`, `depends_on`); dependencia `redis>=5.1.0` en Catalog y Ticketing; `pyproject.toml` (contratos `import-linter` para `redis` en dominio y aplicación).
- **Contratos**: `docs/api/catalog.openapi.yaml` y `docs/api/ticketing.openapi.yaml` (cabecera `X-Cache` y `Cache-Control`). Sin cambios en el contrato de los eventos (ADR 014).
- **Docs**: ADR 004 rev. 3, nota en ADR 014 y README de operación (variables `CACHE_*`, degradación, cómo vaciar la caché).
- **Operación**: un contenedor Redis más (con límite de memoria) y un consumidor más de RabbitMQ en Catalog. Con `CACHE_ENABLED=false` el comportamiento vuelve al actual.
- **Bounded contexts**: Catalog y Ticketing, cada uno dueño de su caché y sus claves; no hay lecturas cruzadas ni cambios en el Gateway.

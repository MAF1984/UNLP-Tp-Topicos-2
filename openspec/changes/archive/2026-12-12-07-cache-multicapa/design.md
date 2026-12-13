# Design — 07-cache-multicapa

## Context

Ver `proposal.md` (Why). Estado verificado en el código de `Development`:

- **No hay caché de lectura en ningún servicio.** Catalog resuelve `GET /events`, `GET /events/{id}` y las secciones con una sesión de PostgreSQL por solicitud (`get_db_session`); Ticketing resuelve `GET /events/{id}/availability` con `PostgresAvailabilityReader` (una consulta por modalidad). Ni Catalog ni Ticketing tienen cliente Redis (`redis` solo está en Gateway y en la web).
- **Un solo Redis en Compose** (`redis`, con volumen) que usan Gateway (salud), la web (sesiones, base 1) y los tests. El ADR 004 exige una instancia distinta para caché, con `allkeys-lru` y `maxmemory`.
- **Visibilidad.** `Event.is_visible_to`: un evento `PUBLISHED` es visible para cualquiera; los demás estados solo para su owner o un admin. Por eso el detalle de un evento `PUBLISHED` es idéntico para todos, aunque la ruta tolere `Authorization` (`get_optional_actor`). Los listados públicos solo incluyen `PUBLISHED` con `ends_at >= now`.
- **Qué cambia cada evento de Catalog** (ADR 014): `published` y `cancelled` cambian el detalle y qué eventos aparecen en el listado; `updated` cambia título, descripción, categoría o participantes (visibles en detalle y listado); `capacity_changed` cambia las secciones del detalle, no el listado.
- **Consumidores existentes.** Ticketing ya consume `catalog.event.#` y `catalog.section.#` (`CatalogEventsHandler`, cola `ticketing.catalog-events`, inbox, esperas y DLQ). Catalog ya tiene `BackgroundTasks` (relay) y `rabbitmq_topology.py` (solo declara el exchange), pero ningún consumidor.
- **BFF.** El navegador nunca habla con el Gateway: la web (Flask) consume el Gateway del lado del servidor y reenvía el token del usuario, también en las rutas públicas. Las capas de navegador y CDN del ADR 004 no tienen dónde aplicar hoy (la web no sirve assets con hash).

## Goals / Non-Goals

**Goals:**
- Que el detalle público, los listados y la disponibilidad se sirvan desde caché con las TTL del ADR 004 y se invaliden por los eventos de Catalog en menos de 5 s.
- Que la caché nunca cambie lo que ve un usuario respecto de PostgreSQL más allá de la ventana de TTL, ni sirva contenido de un actor a otro.
- Que la caída de Redis no produzca errores 5xx ni tumbe la base.

**Non-Goals:**
- CDN, purga por surrogate key, imágenes, SSE, precalentamiento, caché in-process de datos de referencia, búsqueda (ADR 006) y Sala de espera (ADR 003).
- Un lock distribuido contra el stampede entre instancias: el single-flight es por instancia.
- Cambiar el contrato de los eventos de Catalog (ADR 014).

## Decisions

### D1. La caché vive en cada servicio dueño del dato (look-aside), no en el Gateway

Catalog cachea sus lecturas y Ticketing su disponibilidad. La lógica look-aside vive en `application` (puerto `CachePort` y una clase `ReadThrough` sin dependencias de Redis) y el adaptador Redis en `infrastructure`, como pide la arquitectura hexagonal.

| Alternativa | Evaluación |
|---|---|
| **A. Look-aside en el servicio dueño (elegida)** | El servicio sabe cuándo una respuesta no depende del actor (evento `PUBLISHED`) y es quien recibe o produce los eventos que invalidan. Hit ratio alto aunque la web mande el token. |
| B. Caché de respuestas en el Gateway | El Gateway no sabe qué respuestas dependen de la identidad: tendría que cachear solo solicitudes anónimas, pero la web reenvía el token incluso en rutas públicas, así que casi no habría aciertos. Además mezclaría reglas de negocio en el Gateway. Descartada. |
| C. Caché HTTP en la web (BFF) | Solo ayuda a la web, no a otros consumidores, y no ve las invalidaciones. Descartada. |

### D2. Redis de caché dedicado: servicio `redis-cache`

`redis:7-alpine` con `--maxmemory ${CACHE_MAXMEMORY:-128mb} --maxmemory-policy allkeys-lru --save "" --appendonly no`, healthcheck y sin puerto publicado en el host. Catalog y Ticketing comparten esta única instancia con prefijos de clave por servicio (`catalog:` y `ticketing:`); cada uno solo lee y escribe sus claves (decisión confirmada). Variables: `CACHE_ENABLED`, `CACHE_REDIS_URL` (`redis://redis-cache:6379/0`). Con `CACHE_ENABLED` distinto de `true` el servicio usa un adaptador nulo (siempre `BYPASS`) y no abre conexión.

### D3. Qué se cachea, con qué clave y TTL

| Dato | Clave | TTL base (jitter ±15 %) | Condición |
|---|---|---|---|
| Detalle de evento | `catalog:event:{event_id}` | 60 s + 30 s de gracia | solo si el evento está `PUBLISHED` |
| Listado público | `catalog:list:{ns}:{category}:{city}:{page}:{page_size}` | 30 s + 30 s de gracia | siempre (es público) |
| Grilla de asientos | `catalog:seats:{event_id}:{seats_gen}:{section_id}` | 600 s + 30 s de gracia | solo si el evento está `PUBLISHED` |
| Disponibilidad | `ticketing:availability:{event_id}:{seats\|plain}` | 5 s, sin gracia | solo respuestas 200 |

Se guarda el cuerpo JSON ya serializado de la respuesta junto con el vencimiento blando; el TTL real de Redis es el blando más la gracia. `GET /events/mine`, borradores y grillas de borradores, cancelados vistos por su owner, 404 y 422 no se guardan. La grilla de una sección `NUMBERED` puede pesar cientos de KB (hasta 5.000 asientos) y es inmutable una vez publicado el evento, por eso su TTL es de 10 min. El detalle de un `PUBLISHED` se sirve desde caché a cualquier solicitante sin cambiar el contenido; el flujo valida el token como hoy, pero no consulta la base.

### D4. Look-aside con single-flight, `stale-while-revalidate` y jitter

`ReadThrough.get(key, loader, ttl)`:

1. Lee la entrada. Vigente → `HIT`.
2. Ausente → `MISS`: ejecuta `loader` bajo un single-flight por clave (un `asyncio.Future` compartido por las lecturas concurrentes de la instancia) y guarda el resultado.
3. Vencida pero dentro de la gracia → `STALE`: responde el valor anterior y lanza una renovación en segundo plano, también bajo single-flight (se guarda una referencia a la tarea para que no se pierda).
4. Cualquier falla de la caché → el `loader` corre igual (`BYPASS`).

El single-flight es por instancia: con N instancias hay hasta N cargas simultáneas por clave. Un lock distribuido se descarta por complejidad (Non-Goals).

### D5. Una lectura anterior a la invalidación no repone datos viejos (generación)

Cada detalle tiene un contador `catalog:event:{id}:gen`. Antes de consultar PostgreSQL el `loader` lee la generación; al guardar, una escritura condicional (script Lua: `SET` solo si la generación sigue igual) descarta el resultado si hubo una invalidación en el medio. La invalidación hace `INCR gen` y `DEL` del valor en una sola transacción de Redis (`MULTI`). El contador tiene un TTL de 1 h; si se pierde, la comparación falla del lado seguro (no se guarda). Las grillas de asientos usan otro contador, `catalog:event:{id}:seats-gen`, que forma parte de su clave y **solo sube con `cancelled`**: así `updated`, `published` y `capacity_changed` no las tocan (el layout no cambia) y una cancelación deja inalcanzables todas las grillas del evento de una vez, sin tener que listar sus secciones. La escritura condicional compara ese contador. Los listados no necesitan el contador: la versión del namespace ya forma parte de la clave, así que un resultado cargado bajo una versión vieja queda inalcanzable.

### D6. Invalidación en Catalog: consumidor propio de sus eventos

Cola `catalog.cache-invalidation` (quorum, durable) enlazada a `ticketera.events` con `catalog.event.#` y `catalog.section.#`, con colas de espera `.wait.1` a `.wait.4` y DLQ, copiando el patrón de `ticketing.catalog-events` (sin librería compartida, como en la decisión D1 del change 06 y el ADR 001). Vive en `BackgroundTasks` y arranca con `CATALOG_BACKGROUND_ENABLED` y `CACHE_ENABLED`.

- `published`, `updated`, `cancelled` → `INCR gen` + `DEL catalog:event:{id}` e `INCR catalog:list:ns`.
- `capacity_changed` → solo `INCR gen` + `DEL` del detalle (el listado no incluye secciones).
- `cancelled` → además `INCR seats-gen`, que deja inalcanzables las grillas del evento.
- **Sin inbox**: borrar y subir un contador son idempotentes (una entrega repetida solo invalida de más). Evita una tabla nueva en Catalog.
- Un tipo desconocido bajo `catalog.event.#` se ignora con `WARNING`; un payload sin `event_id` falla, se reintenta y termina en DLQ.
- Consumir los eventos propios por el broker tiene una latencia de relay (≈ 1 s) más el consumo; cabe en el criterio de 5 s. No se invalida de forma síncrona en la ruta de escritura: la sesión se confirma después de la respuesta (`get_db_session`) y borrar antes de confirmar dejaría que un lector repoblara el valor viejo.

### D7. Invalidación de la disponibilidad: después del commit de la proyección

`CatalogEventsHandler` ya aplica `published`, `cancelled` y `capacity_changed`. Se agrega al `UnitOfWork` un registro de acciones posteriores al commit (`after_commit`) que ejecuta el borrado de `ticketing:availability:{event_id}:*` solo cuando la transacción se confirmó, así el lector no repuebla un valor anterior mientras la transacción está abierta. Un evento obsoleto (ignorado por `occurred_at`) no registra la acción. Los cambios por holds y ventas no invalidan: se reflejan por TTL (≤ 5 s).

### D8. Degradación: timeouts, circuit breaker y límite de concurrencia

El adaptador Redis aplica un plazo corto a cada operación (`CACHE_OP_TIMEOUT_MS`, 100 por defecto). Un breaker (patrón de `circuit_breaker.py` de Ticketing, copiado) abre tras `CACHE_BREAKER_FAILURES` (5) fallos consecutivos y prueba de nuevo a los `CACHE_BREAKER_RESET_S` (10). Con la caché no disponible las lecturas pasan por un semáforo (`CACHE_FALLBACK_CONCURRENCY`, 20 por instancia): las que exceden esperan su turno en lugar de fallar, de modo que la base no recibe una avalancha. Un tope de operaciones simultáneas contra Redis (`CACHE_MAX_CONCURRENT_OPS`, 64 por instancia, con un pool de conexiones del mismo tamaño) hace que una ráfaga haga cola en la instancia en lugar de abrir cientos de conexiones; el plazo de 100 ms se mide sobre la operación y no sobre la espera de su turno (se midió que sin el tope una ráfaga de 1.000 lecturas simultáneas vencía el plazo y degradaba a lecturas directas). Las invalidaciones no se omiten: si Redis falla, el mensaje se reintenta (D6).

### D9. Camino de compra sin caché y `Cache-Control`

`HoldService` y `OrderService` no reciben ningún puerto de caché (se verifica con un test que inyecta una caché con datos viejos). Un middleware de Ticketing agrega `Cache-Control: no-store` a `/holds` y `private, no-store` a `/orders`, sin pisar el que ya fija `GET /orders`. No se agregan `Cache-Control` públicos ni `ETag` en Catalog: las rutas toleran `Authorization`, la web es el único cliente y es server-side.

### D10. Observabilidad

Cabecera `X-Cache` (`HIT`, `MISS`, `STALE`, `BYPASS`) en las respuestas cacheables y métricas en el registro Prometheus de cada servicio (ADR 013): `cache_requests_total{service,cache,outcome}`, `cache_invalidations_total{service,cache,event_type}` y `cache_breaker_state{service}`. El Gateway ya copia todas las cabeceras del upstream salvo las hop-by-hop, así que reenvía `X-Cache` sin cambios (se fija con un test).

### D11. Dependencias y arquitectura

`redis>=5.1.0` (cliente asíncrono) en Catalog y Ticketing; `redis` se agrega a los módulos prohibidos de `catalog_app.domain/application` y `ticketing_app.domain/application` en `import-linter`. Los tests usan una caché en memoria (fake del puerto) para la lógica y el `redis-cache` real de Compose para el adaptador (el script Lua no lo soporta un fake).

### D12. ADR

Se revisa el ADR 004 (rev. 3: caché en el servicio dueño, claves, generación, invalidación por eventos, degradación) en lugar de crear un ADR nuevo, y se agrega una nota al ADR 014 (nuevo consumidor `catalog.cache-invalidation`).

## Diagramas

**Lectura con caché (acierto, fallo y degradación)**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente / Web
    participant API as Catalog API
    participant RT as ReadThrough
    participant R as redis-cache
    participant DB as PostgreSQL

    C->>API: GET /events/{id}
    API->>RT: get("catalog:event:{id}", loader)
    RT->>R: GET valor + gen
    alt vigente
        R-->>RT: valor
        RT-->>API: HIT
    else ausente
        RT->>RT: single-flight (1 carga por clave)
        RT->>DB: SELECT evento y secciones
        DB-->>RT: filas
        RT->>R: SET si gen no cambió (Lua)
        RT-->>API: MISS
    else vencida dentro de la gracia
        RT-->>API: STALE (valor anterior)
        RT-)DB: renovación en segundo plano
    else Redis caído o breaker abierto
        RT->>DB: SELECT (límite de concurrencia)
        RT-->>API: BYPASS
    end
    API-->>C: 200 + X-Cache
```

**Invalidación por eventos de Catalog**

```mermaid
sequenceDiagram
    autonumber
    participant O as Owner
    participant CAT as Catalog API
    participant DB as PostgreSQL
    participant RL as Relay (outbox)
    participant MQ as RabbitMQ
    participant INV as catalog.cache-invalidation
    participant R as redis-cache
    participant TKT as Ticketing (consumidor)

    O->>CAT: PATCH /events/{id} (título)
    CAT->>DB: UPDATE evento + INSERT outbox (misma tx)
    CAT-->>O: 200
    RL->>MQ: catalog.event.updated.v1
    MQ->>INV: mensaje
    INV->>R: MULTI: INCR gen, DEL detalle, INCR namespace listados (y seats-gen si es cancelled)
    INV-->>MQ: ack
    MQ->>TKT: mismo mensaje (cola ticketing.catalog-events)
    TKT->>TKT: proyecta y, tras el commit, DEL disponibilidad
    Note over INV,R: Si Redis falla: espera .wait.n y reintento (hasta 5), luego DLQ. El TTL acota la desactualización.
```

**Camino de compra (nunca lee de caché)**

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant TKT as Ticketing API
    participant DB as PostgreSQL
    participant R as redis-cache

    C->>TKT: GET /events/{id}/availability
    TKT->>R: lectura informativa (TTL 5 s)
    R-->>TKT: HIT o MISS
    TKT-->>C: 200 (puede tener hasta 5 s)
    C->>TKT: POST /holds (Idempotency-Key)
    TKT->>DB: INSERT con índice único parcial
    Note over TKT,R: HoldService y OrderService no tienen puerto de caché
    TKT-->>C: 201 o 409 (Cache-Control: no-store)
```

## Risks / Trade-offs

- **[Invalidación perdida o tardía]** → TTL como red de seguridad (60 s detalle, 30 s listados, 5 s disponibilidad), reintento y DLQ en el consumidor, y la métrica de invalidaciones. El criterio de 5 s vale cuando el broker está sano.
- **[Carrera lectura/invalidación repone un valor viejo]** → generación por detalle y escritura condicional (D5); en listados, la versión del namespace en la clave.
- **[Tamaño de las grillas]** → una sección de 5.000 asientos serializa a cientos de KB y un evento puede tener varias. `maxmemory` de 128 MB y `allkeys-lru` acotan el uso; si la presión de memoria se vuelve un problema, se sube `CACHE_MAXMEMORY` o se baja el TTL de las grillas. La carga de una grilla ya es una consulta única gracias al single-flight.
- **[Stampede entre instancias]** → el single-flight es por instancia: con N instancias hay hasta N cargas. Aceptado a esta escala; un lock distribuido queda como mejora.
- **[Redis compartido entre Catalog y Ticketing]** → un solo punto de memoria: se acota con `maxmemory` y `allkeys-lru`; las claves van con prefijo por servicio. Si hiciera falta aislamiento, se separa en dos instancias sin cambiar el código (otra URL).
- **[Duplicación del código de caché y del consumidor entre servicios]** → se mantiene el criterio de database-per-service sin librería compartida (ADR 001, change 06); se evalúa extraer cuando haya un tercer consumidor.
- **[Sonar y protocolos sin TLS]** → `redis://` dentro de la red de Compose podría marcarse como el `amqp://` del change 06 (`python:S5332`, ya aceptado como deuda). Se revisa en el PR y, si aparece, se documenta igual que aquel.
- **[Datos desactualizados de disponibilidad hasta 5 s]** → es informativa y la compra no la usa (ADR 004, regla 1); la UI tolera el 409.

## Migration Plan

1. Agregar `redis-cache` a Compose y las variables `CACHE_*`. En el entorno de desarrollo `CACHE_ENABLED` vale `true` por defecto; en un entorno existente conviene desplegar primero con `CACHE_ENABLED=false`, sin cambios de comportamiento.
2. Desplegar Ticketing (cabeceras de compra, caché de disponibilidad y `after_commit`) y Catalog (caché y consumidor).
3. Activar `CACHE_ENABLED=true` en Catalog y luego en Ticketing; verificar `X-Cache` y las métricas.
4. **Rollback**: `CACHE_ENABLED=false` (sin migraciones de base de datos). Vaciar la caché: `docker compose exec redis-cache redis-cli FLUSHALL` (solo afecta a la caché).

## Decisiones confirmadas

Las decisiones que estaban abiertas se confirmaron con el equipo:

1. **Ubicación de la caché**: en cada servicio dueño (D1), no en el Gateway.
2. **Una única instancia `redis-cache` compartida** por Catalog y Ticketing, con prefijos de clave por servicio (D2).
3. **Grilla de asientos de Catalog**: **sí se cachea** (D3), con TTL de 10 min porque el layout es inmutable una vez publicado, e invalidación solo por `catalog.event.cancelled.v1` (D5, D6).
4. **`GET /events/{id}/sections`**: no se cachea por separado; el detalle ya incluye las secciones.
5. **Disponibilidad**: se invalida por la proyección de Catalog y por TTL; sin aviso desde Ticketing en cada hold.
6. **Capas de navegador y CDN**: fuera de alcance (la web es BFF del lado del servidor).
7. **Parámetros por defecto**: TTL 60 s (detalle), 30 s (listados), 600 s (grillas) y 5 s (disponibilidad), gracia 30 s, jitter ±15 %, plazo de Redis 100 ms, breaker 5 fallos y 10 s, concurrencia directa 20 por instancia y `maxmemory` 128 MB.
8. **Single-flight por instancia**, sin lock distribuido.
9. **ADR**: revisar el 004 (rev. 3) en lugar de crear un ADR 015.
10. **Redis sin autenticación ni TLS** dentro de la red de Compose (desarrollo), con el riesgo de Sonar descrito arriba.

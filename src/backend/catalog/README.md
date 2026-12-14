# Catalog Service (`catalog_app`)

Microservicio responsable del **Bounded Context de Catálogo de Eventos, Inventario Base y Búsqueda Multicriterio** de ByteTicket. Es la fuente de verdad de los eventos, sus sedes, participantes, secciones numeradas/generales y del flag `requires_queue`. Además, sirve lecturas de alto tráfico aceleradas con **caché Look-Aside en Redis**, ofrece **búsqueda Full-Text Search tolerante a typos** en PostgreSQL y propaga sus cambios al resto del ecosistema mediante el **patrón Outbox** sobre RabbitMQ.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8002` *(solo accesible en la red interna, detrás del API Gateway)* |
| **Persistencia** | PostgreSQL 16 — esquema aislado `catalog` (rol `catalog_svc`) + extensiones `unaccent` y `pg_trgm` |
| **Caché de lectura** | Redis 7 dedicado (`redis-cache`, `allkeys-lru`, sin persistencia) |
| **Mensajería** | RabbitMQ — **publica** en `ticketera.events` (outbox relay) y **consume** `catalog.cache-invalidation` |
| **Contrato OpenAPI** | [`docs/api/catalog.openapi.yaml`](../../../docs/api/catalog.openapi.yaml) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 004](../../../docs/adr/004-Estrategia%20de%20caché%20multicapa.md) · [ADR 006](../../../docs/adr/006-Búsqueda%20multicriterio.md) · [ADR 010](../../../docs/adr/010-Autenticación%20y%20autorización.md) · [ADR 011](../../../docs/adr/011-Modelo%20de%20inventario%20numerado%20y%20no%20numerado.md) · [ADR 014](../../../docs/adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md) |
| **Specs OpenSpec** | [`catalog-events`](../../../openspec/specs/catalog-events/spec.md) · [`catalog-inventory`](../../../openspec/specs/catalog-inventory/spec.md) · [`catalog-event-relay`](../../../openspec/specs/catalog-event-relay/spec.md) · [`catalog-read-cache`](../../../openspec/specs/catalog-read-cache/spec.md) · [`catalog-cache-invalidation`](../../../openspec/specs/catalog-cache-invalidation/spec.md) · [`catalog-event-search`](../../../openspec/specs/catalog-event-search/spec.md) · [`catalog-search-cache`](../../../openspec/specs/catalog-search-cache/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Ciclo de vida de eventos (`DRAFT → PUBLISHED → CANCELLED`):** gestiona metadatos del evento (título, descripción, categoría, fechas, sede, participantes en JSONB y `requires_queue`), aplicando control de *ownership* (`event_owner` solo modifica sus propios eventos; `admin` cualquiera) con validación local de JWT `ES256` vía JWKS.
- **Inventario base numerado y general (ADR 011):**
  - Secciones `NUMBERED`: generador automático por filas y columnas (hasta `5.000` asientos con coordenadas `coord_x`, `coord_y`).
  - Secciones `GENERAL`: capacidad numérica, precio en centavos (`price_cents`), moneda y límite por orden (`max_per_order`).
  - Al publicar, las secciones quedan inmutables salvo ajustes controlados de capacidad en zonas generales (`catalog.section.capacity_changed.v1`).
- **Búsqueda multicriterio FTS + tolerancia a typos (ADR 006 rev. 3):** `GET /events/search` usa PostgreSQL Full-Text Search (`tsvector` ponderado con configuración `spanish` + `unaccent`) combinado con similitud de trigramas (`pg_trgm`). El índice se actualiza en la misma transacción del evento (**lag cero**).
- **Caché Look-Aside con invalidación reactiva (ADR 004):** acelera listados, detalles, grillas de asientos y búsquedas (`TTL 30 s`) en `redis-cache`, exponiendo el estado real en la cabecera `X-Cache` (`HIT`, `MISS`, `STALE`, `BYPASS`). Ante caída de Redis, un *Circuit Breaker* degrada limpiamente a PostgreSQL sin devolver `5xx` (en pruebas de estrés de 2.000 eventos, el `p95` bajó de `~3 s` sin caché a **`23.8 ms`** con caché caliente).
- **Relay de eventos de dominio vía Outbox (ADR 014):** toda publicación, edición, cancelación o cambio de capacidad escribe en `catalog.outbox` dentro de la misma transacción SQL. Un worker en segundo plano publica a RabbitMQ con *publisher confirms* y `mandatory=True` para garantizar que ningún evento se pierda ni quede sin rutear silenciosamente.

---

## 2. Arquitectura Interna y Contexto

```mermaid
flowchart LR
    GW["API Gateway (:8000)"] -->|"HTTP /events*"| API

    subgraph Catalog["Catalog Service (:8002)"]
        API["Infrastructure / API<br/>routes/events.py · cache_headers.py<br/>jwks_verifier.py"]
        APP["Application<br/>EventService · InventoryService<br/>Search · ReadThrough · OutboxRelay<br/>CacheInvalidation"]
        DOM["Domain<br/>Event · InventorySection · Seat"]
        DBAD["DB Adapters<br/>Repositories · FTS Search · Relay"]
        CAC["Cache Adapter<br/>RedisCache / NullCache + Breaker"]
        MSG["Messaging Adapters<br/>Publisher (mandatory) · Consumer"]

        API --> APP
        APP --> DOM
        APP --> DBAD
        APP --> CAC
        APP --> MSG
    end

    DBAD --> PG[("PostgreSQL 16<br/>esquema: catalog<br/>FTS + pg_trgm + outbox")]
    CAC --> RC[("redis-cache<br/>allkeys-lru")]
    MSG -->|"Publica catalog.event.*<br/>y catalog.section.*"| RMQ(("RabbitMQ<br/>ticketera.events"))
    RMQ -->|"catalog.cache-invalidation"| MSG
    RMQ -.->|"Proyectan catálogo"| CONS["Ticketing · Recommendation<br/>Waiting Room"]
    API -.->|"JWKS"| ID["Identity (:8001)"]

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef redis fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb

    class GW,API,CONS edge
    class APP app
    class DOM dom
    class DBAD,CAC,MSG adp
    class PG db
    class RC redis
    class RMQ mq
    class ID sec
    style Catalog fill:transparent,stroke:#6366f1,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Ciclo de vida de un evento y publicación Outbox → RabbitMQ

```mermaid
stateDiagram-v2
    [*] --> DRAFT: POST /events (event_owner / admin)
    DRAFT --> DRAFT: PATCH /events/{id} · Alta/Edición/Baja de secciones
    DRAFT --> PUBLISHED: POST /events/{id}/publish (requiere ≥1 sección)
    PUBLISHED --> PUBLISHED: PATCH (metadatos / requires_queue) · Ajuste capacidad zona
    PUBLISHED --> CANCELLED: POST /events/{id}/cancel
    DRAFT --> CANCELLED: POST /events/{id}/cancel
    CANCELLED --> [*]: Inmutable

    classDef draft fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef pub fill:#065f46,stroke:#34d399,color:#ecfdf5
    classDef canc fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    class DRAFT draft
    class PUBLISHED pub
    class CANCELLED canc
```

```mermaid
sequenceDiagram
    actor O as Organizador / Admin
    participant CAT as Catalog (:8002)
    participant PG as PostgreSQL (catalog)
    participant RELAY as Outbox Relay (worker)
    participant RMQ as RabbitMQ (ticketera.events)
    participant SUB as Ticketing · Reco · Waiting Room · Catalog Cache

    rect rgba(59, 130, 246, 0.12)
    O->>CAT: POST /events/{id}/publish
    CAT->>PG: BEGIN TX: status=PUBLISHED + INSERT audit_log + INSERT catalog.outbox
    PG-->>CAT: COMMIT
    CAT-->>O: 200 OK (PUBLISHED)
    end

    rect rgba(249, 115, 22, 0.12)
    loop Cada 1 s (OUTBOX_RELAY_INTERVAL_S)
        RELAY->>PG: SELECT pendientes ORDER BY seq
        RELAY->>RMQ: Publish catalog.event.published.v1 (confirms + mandatory=True)
        alt Ruteado y confirmado
            RELAY->>PG: UPDATE published_at = NOW()
        else UNROUTABLE o RabbitMQ caído
            RELAY->>PG: attempts++, last_error='UNROUTABLE: ...' (preserva orden)
        end
    end

    RMQ-->>SUB: Entrega asíncrona a colas quorum (proyección + invalidación de caché)
    end
```

### 3.2. Lectura con Caché Look-Aside y degradación sin 5xx

```mermaid
flowchart TD
    REQ["GET /events · /events/{id} · /events/search"] --> CHK{"¿CACHE_ENABLED y<br/>Breaker cerrado?"}
    CHK -- No --> DB1["Consulta PostgreSQL<br/>(FTS / índices)"] --> R1["200 OK · X-Cache: BYPASS"]
    CHK -- Sí --> RED{"Buscar clave en<br/>redis-cache"}
    RED -- HIT --> R2["200 OK · X-Cache: HIT"]
    RED -- MISS --> DB2["Consulta PostgreSQL"] --> SET["Guardar en redis-cache con TTL"] --> R3["200 OK · X-Cache: MISS"]
    RED -- Error / Timeout --> BRK["Registrar fallo en Breaker<br/>Fallback a PostgreSQL"] --> R4["200 OK · X-Cache: BYPASS"]

    classDef req fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef dec fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef hit fill:#065f46,stroke:#34d399,color:#ecfdf5
    classDef warn fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef red fill:#7f1d1d,stroke:#f87171,color:#fef2f2

    class REQ req
    class CHK,RED dec
    class DB1,DB2 db
    class SET red
    class R2 hit
    class R1,R3,R4,BRK warn
```

---

## 4. API HTTP y Control de Acceso

Contrato formal completo en [`docs/api/catalog.openapi.yaml`](../../../docs/api/catalog.openapi.yaml).

| Método y Ruta | Acceso | Caché (`X-Cache`) | Descripción |
| :--- | :---: | :---: | :--- |
| `GET /events` | Pública | Sí (invalidado por namespace) | Listado paginado de eventos `PUBLISHED` |
| `GET /events/search` | Pública | Sí (`TTL 30 s`) | Búsqueda multicriterio FTS + `pg_trgm`: `q`, `category`, `city`, `from`, `to`, `min_price_cents`, `max_price_cents`, `organizer`, `participant`, `sort=relevance\|date`, `page`, `page_size` |
| `GET /events/mine` | `event_owner`, `admin` | No (`BYPASS`) | Eventos propios del organizador (incluye `DRAFT` y `CANCELLED`) |
| `GET /events/{event_id}` | Pública (`PUBLISHED`) / Dueño (`DRAFT`) | Sí (solo `PUBLISHED`) | Detalle completo del evento, sede, participantes y `requires_queue` |
| `POST /events` | `event_owner`, `admin` | No | Crea un evento en estado `DRAFT` |
| `PATCH /events/{event_id}` | Dueño / `admin` | No | Edita metadatos o activa/desactiva `requires_queue` (emite `updated.v1` si está publicado) |
| `POST /events/{event_id}/publish` | Dueño / `admin` | No | Publica el evento y emite `catalog.event.published.v1` |
| `POST /events/{event_id}/cancel` | Dueño / `admin` | No | Cancela el evento y emite `catalog.event.cancelled.v1` |
| `GET /events/{event_id}/sections` | Pública / Dueño | Sí (publicados) | Lista secciones numeradas y generales del evento |
| `POST /events/{event_id}/sections` | Dueño / `admin` | No | Crea una sección (`NUMBERED` con filas o `GENERAL` con capacidad) |
| `PATCH /events/{event_id}/sections/{section_id}` | Dueño / `admin` | No | Edita sección (o ajusta capacidad en zona publicada emitiendo `capacity_changed.v1`) |
| `DELETE /events/{event_id}/sections/{section_id}` | Dueño / `admin` | No | Elimina una sección (solo en `DRAFT`) |
| `GET /events/{event_id}/sections/{section_id}/seats` | Pública / Dueño | Sí (publicados) | Grilla de asientos de una sección `NUMBERED` |
| `GET /health` / `GET /metrics` | Interna | — | Salud del servicio y métricas Prometheus |

---

## 5. Modelo de Datos y Eventos (RabbitMQ)

### 5.1. Tablas del esquema `catalog` (migraciones `0001` a `0003`)

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#312e81', 'primaryTextColor': '#ffffff', 'primaryBorderColor': '#818cf8', 'lineColor': '#818cf8', 'textColor': '#f8fafc', 'attributeBackgroundColorOdd': '#1e293b', 'attributeBackgroundColorEven': '#0f172a'}}}%%
erDiagram
    EVENTS ||--o{ INVENTORY_SECTIONS : "contiene"
    INVENTORY_SECTIONS ||--o{ SEATS : "genera (si NUMBERED)"
    EVENTS {
        uuid id PK
        uuid owner_id
        varchar title
        text description
        varchar category
        varchar status
        timestamptz starts_at
        timestamptz ends_at
        varchar venue_name
        varchar venue_city
        jsonb participants
        boolean requires_queue
        tsvector search_vector
    }
    INVENTORY_SECTIONS {
        uuid id PK
        uuid event_id FK
        varchar name
        varchar section_type
        int price_cents
        varchar currency
        int capacity
        int max_per_order
    }
    SEATS {
        uuid id PK
        uuid section_id FK
        varchar row_label
        int seat_number
        int coord_x
        int coord_y
    }
    OUTBOX {
        uuid id PK
        bigint seq
        varchar event_type
        uuid aggregate_id
        jsonb payload
        timestamptz published_at
        int attempts
        text last_error
    }
    AUDIT_LOG {
        uuid id PK
        uuid actor_id
        varchar action
        varchar resource_type
        varchar resource_id
        jsonb previous_state
        jsonb new_state
        varchar trace_id
    }
```

### 5.2. Contrato de eventos en `ticketera.events` (ADR 014)

| Routing Key | Dirección | Consumidores | Propósito |
| :--- | :---: | :--- | :--- |
| `catalog.event.published.v1` | Publica | `ticketing`, `recommendation`, `waiting-room`, `catalog` (caché) | Snapshot completo del evento y secciones para proyectar venta, embeddings y cola virtual |
| `catalog.event.updated.v1` | Publica | `ticketing`, `recommendation`, `waiting-room`, `catalog` (caché) | Actualiza metadatos y flag `requires_queue`; invalida listados y búsquedas en caché |
| `catalog.event.cancelled.v1` | Publica | `ticketing`, `recommendation`, `waiting-room`, `catalog` (caché) | Detiene ventas, retira de recomendaciones/cola e invalida caché |
| `catalog.section.capacity_changed.v1` | Publica | `ticketing`, `catalog` (caché) | Ajusta cupo de zona general e invalida detalle de sección (no invalida búsquedas) |

> **Topología de auto-invalidación:** Catalog declara la cola quorum `catalog.cache-invalidation` (enlazada a `catalog.event.#` y `catalog.section.#`) con 4 colas de espera exponencial (`*.wait.1..4`) y `catalog.cache-invalidation.dlq`.

---

## 6. Integraciones y Relaciones con el Ecosistema

| Relación | Servicio | Protocolo | Propósito |
| :--- | :--- | :---: | :--- |
| **Consumido por** | `gateway` | HTTP | Todas las operaciones públicas y de organizador `/events*` |
| **Verifica tokens con** | `identity` | HTTP (JWKS) | Validación local de JWT ES256 y extracción de `sub`/`role` para ownership |
| **Produce eventos para** | `ticketing`, `recommendation`, `waiting-room` | RabbitMQ (`ticketera.events`) | Proyección de inventario vendible, indexación RAG y activación de sala de espera |
| **Depende de** | `postgres`, `redis-cache`, `rabbitmq` | TCP | Persistencia + FTS, caché Look-Aside (degradable) y bus de eventos |

---

## 7. Configuración, Observabilidad y Comandos Docker

| Variable | Por defecto (Compose) | Efecto |
| :--- | :--- | :--- |
| `PORT` | `8002` | Puerto interno del servicio |
| `CATALOG_DATABASE_URL` | `postgresql+asyncpg://catalog_svc:...@postgres:5432/ticketera_db` | Conexión de runtime con rol restringido al esquema `catalog` |
| `CATALOG_BACKGROUND_ENABLED` | `true` | Activa el relay del outbox y el consumidor de invalidación de caché |
| `EVENTS_EXCHANGE` / `OUTBOX_RELAY_INTERVAL_S` | `ticketera.events` / `1` | Exchange topic y cadencia de despacho del outbox |
| `CACHE_ENABLED` / `CACHE_REDIS_URL` | `true` / `redis://redis-cache:6379/0` | Activa o desactiva la caché Look-Aside (`false` lee directo de PostgreSQL) |
| `CACHE_SEARCH_TTL_S` | `30` | TTL en segundos para resultados de `GET /events/search` |
| `IDENTITY_SERVICE_URL` | `http://identity:8001` | Fuente del JWKS para validar tokens |

### Observabilidad y comandos

- **Métricas Prometheus (`GET /metrics`):** latencias HTTP + `cache_requests_total`, `cache_invalidations_total` y `cache_breaker_state`.
- **Logs JSON:** incluyen `service="catalog"`, `trace_id`, `request_id` y estado del relay/caché.

```bash
# Levantar Catalog y dependencias
docker compose up -d --build postgres rabbitmq redis-cache catalog gateway

# Correr tests de Catalog (eventos, inventario, relay, caché, búsqueda FTS)
docker compose --profile test run --rm test-runner pytest src/backend/tests/catalog -v

# Inspeccionar eventos pendientes en el outbox
docker compose exec postgres psql -U admin -d ticketera_db -c "SELECT seq, event_type, attempts, last_error FROM catalog.outbox WHERE published_at IS NULL ORDER BY seq;"
```

# Design — 02-catalog-events

## Context

Ver `proposal.md` para la motivación y alcance. El proyecto cuenta con `gateway_app` (puerto `8000`) e `identity_app` (puerto interno `8001`) bajo Arquitectura Hexagonal, validación stateless ES256 vía JWKS, middleware ASGI transversal de observabilidad/RBAC y PostgreSQL 16 con esquemas lógicos separados (`identity`).

Este diseño incorpora **Catalog Service** (`catalog_app`, puerto interno `8002`), dueño de eventos, metadatos de sede/participantes, ciclo de vida e inventario base (`NUMBERED` y `GENERAL`), integrado detrás del API Gateway.

## Goals / Non-Goals

**Goals:**
- Implementar `src/backend/catalog/catalog_app/` respetando estrictamente Arquitectura Hexagonal (`domain`, `application`, `infrastructure`) verificada por `import-linter`, más contrato `independence` entre `gateway_app`, `identity_app` y `catalog_app`.
- Aislar persistencia en el esquema `catalog` con rol PostgreSQL de mínimo privilegio `catalog_svc` (sin acceso a `identity` ni `public`), `version_table_schema="catalog"`, tabla `catalog.audit_log` append-only y tabla `catalog.outbox`.
- Modelar eventos, secciones `NUMBERED` (generador por filas, hasta 5000 asientos) y `GENERAL` (capacidad y precio/moneda), máquina de estados del evento, serialización concurrente (`SELECT ... FOR UPDATE`) y reglas de inmutabilidad acordes a `ADR 011` rev. 2.
- Aplicar defensa en profundidad (ADR 010): validación local de JWT ES256 vía JWKS y enforcement de RBAC + ownership dentro de `catalog_app`, tolerando `Authorization` inválido como anónimo en rutas de consulta pública con auth opcional.
- Integrar las rutas de catálogo en `gateway_app` (`route_table.py`, `HttpxUpstreamProxy` y path normalizado en `proxy.py`).

**Non-Goals:**
- Holds, reservas, órdenes, pagos, locks de compra, reembolsos por cancelación ni decremento transaccional de stock (pertenecen a `03-ticketing`, ADR 002/008/009).
- CRUD independiente de entidades `Venue` o `Participant` (en Etapa I se embeben en `Event`).
- Búsqueda Full-Text (PostgreSQL FTS) y ranking multicriterio avanzado (Etapa III, ADR 006).
- Caché Look-Aside en Redis y encabezados `Cache-Control`/`ETag` (Etapa II, ADR 004).
- Worker/relay activo de `catalog.outbox` hacia RabbitMQ (se persiste el outbox atómicamente en BD y el relay se conecta en `03-ticketing` / Etapa II).
- Revocación inmediata de tokens de owners degradados/deshabilitados (limitación diferida del ADR 010, vida máxima 15 min) y transferencia de ownership entre usuarios.

## Decisions

### 1. Límite de responsabilidades Catalog vs Ticketing (ADRs 001 rev. 3, 011 rev. 2 y 002)
- **Decisión:** `Catalog` es fuente de verdad de la **definición del evento y su inventario base** (`events`, `inventory_sections`, `seats`). Al publicar (`DRAFT -> PUBLISHED`), el layout numerado queda congelado (`LAYOUT_IMMUTABLE`). `Ticketing` (`03-ticketing`) es dueño exclusivo del **estado transaccional de ventas** (`seat_allocation`, `zone_hold`, `orders`, `tickets`) y sincroniza el inventario consumiendo los eventos de `catalog.outbox` (`catalog.event.published.v1`, `catalog.section.capacity_changed.v1`, `catalog.event.cancelled.v1`).
- **Ajuste de capacidad en `GENERAL` publicada:** En `02-catalog-events` el dominio valida `capacity >= max(1, min_required_capacity)` con `min_required_capacity = 0` (limitación temporal documentada hasta integrar `03-ticketing`, donde `Ticketing` validará `capacity >= held + sold` o recibirá el evento de cambio).
- **Alternativa descartada:** Que Catalog solo guarde una plantilla abstracta y Ticketing materialice `seats` al publicar. Descartada porque el `event_owner` necesita previsualizar/validar su mapa de asientos antes de publicar y los clientes consultan el mapa desde el catálogo.

### 2. Estructura Hexagonal de `catalog_app` y contratos `import-linter`
```text
src/backend/catalog/
├── Dockerfile
├── README.md
├── alembic.ini
├── requirements.txt
├── alembic/
│   ├── env.py                               # CREATE SCHEMA IF NOT EXISTS catalog + commit() + version_table_schema="catalog"
│   └── versions/
│       └── 0001_initial_catalog_schema.py   # events, inventory_sections, seats, audit_log, outbox, rol catalog_svc
└── catalog_app/
    ├── __init__.py
    ├── main.py                              # create_app(token_verifier=..., session_factory=...)
    ├── domain/
    │   ├── entities.py                      # Event, VenueData, ParticipantData, InventorySection, Seat, RowSpec, EventStatus, SectionType, Actor
    │   └── exceptions.py                    # CatalogError hierarchy (sin referencias a HTTP en dominio puro)
    ├── application/
    │   ├── ports.py                         # EventRepositoryPort, SectionRepositoryPort, AuditLogPort, OutboxPort, TokenVerifierPort
    │   ├── event_service.py                 # Create, Update, Publish, Cancel, ListPublic, GetById, ListMine
    │   └── inventory_service.py             # AddSection, UpdateSection, DeleteSection, ListSections, ListSeats
    └── infrastructure/
        ├── db/
        │   ├── session.py                   # Async engine + sessionmaker con CATALOG_DATABASE_URL (catalog_svc)
        │   ├── models.py                    # SQLModel/SQLAlchemy tables en schema="catalog"
        │   └── repositories.py              # PostgresEventRepository (FOR UPDATE), PostgresSectionRepository, PostgresAuditLogRepository, PostgresOutboxRepository
        ├── security/
        │   └── jwks_verifier.py             # Copia mínima dedicada (ES256, caché 10 min, cooldown 30 s, IDENTITY_SERVICE_URL)
        └── api/
            ├── schemas.py                   # Pydantic v2 DTOs (RowSpecInput, paginación, VenueInput, ParticipantInput)
            ├── dependencies.py              # get_current_actor (obligatorio) y get_optional_actor (público tolerante)
            ├── errors.py                    # Mapeo CatalogError + RequestValidationError + Exception -> {"error": {code, message, request_id}}
            └── routes/
                ├── health.py                # GET /health
                └── events.py                # /events, /events/mine, /events/{id}, /publish, /cancel, /sections, /sections/{sid}, /seats
```
- **Contratos `import-linter` en `pyproject.toml`:**
  - `root_packages = ["gateway_app", "identity_app", "catalog_app"]`.
  - 2 contratos `forbidden` para `catalog_app.domain` y `catalog_app.application`.
  - 1 contrato `independence` entre `gateway_app`, `identity_app` y `catalog_app` (criterio 3 del ADR 001).
- **Verificador JWKS (A4):** Copia mínima dedicada en `catalog_app/infrastructure/security/jwks_verifier.py` usando `IDENTITY_SERVICE_URL` (se extraerá a paquete compartido cuando exista un tercer consumidor).

### 3. Esquema PostgreSQL `catalog`, integridad, auditoría, outbox y concurrencia
- **`catalog.events`:** `id (UUID PK)`, `owner_id (UUID NOT NULL)`, `title (VARCHAR(200))`, `description (TEXT)`, `category (VARCHAR(64))`, `status (VARCHAR(16))`, `starts_at (TIMESTAMPTZ)`, `ends_at (TIMESTAMPTZ)`, `venue_name (VARCHAR(200))`, `venue_address (VARCHAR(300))`, `venue_city (VARCHAR(120))`, `participants (JSONB)`, `published_at`, `cancelled_at`, `created_at`, `updated_at`.
  - `CHECK (status IN ('DRAFT', 'PUBLISHED', 'CANCELLED'))`, `CHECK (ends_at > starts_at)`.
  - Índices en `(status, starts_at, id)` y `(owner_id)`.
- **`catalog.inventory_sections`:** `id (UUID PK)`, `event_id (UUID FK -> catalog.events.id ON DELETE CASCADE)`, `name (VARCHAR(120))`, `section_type (VARCHAR(16))`, `price_cents (INTEGER)`, `currency (VARCHAR(3) DEFAULT 'ARS')`, `capacity (INTEGER)`, `max_per_order (INTEGER)`, `created_at`, `updated_at`.
  - `CHECK (section_type IN ('NUMBERED', 'GENERAL'))`, `CHECK (price_cents >= 0)`, `CHECK (capacity >= 1)`, `CHECK (max_per_order >= 1 AND max_per_order <= capacity AND max_per_order <= 20)`.
  - Índice único funcional `(event_id, lower(btrim(name)))`.
- **`catalog.seats`:** `id (UUID PK)`, `section_id (UUID FK -> catalog.inventory_sections.id ON DELETE CASCADE)`, `row_label (VARCHAR(16))`, `seat_number (INTEGER >= 1)`, `coord_x (INTEGER)`, `coord_y (INTEGER)`.
  - Restricción única `(section_id, row_label, seat_number)`.
- **`catalog.audit_log` (append-only, ADR 005):** `id (UUID PK)`, `actor_id (UUID)`, `action (VARCHAR(64))`, `resource_type (VARCHAR(32))`, `resource_id (VARCHAR(64))`, `previous_state (JSONB)`, `new_state (JSONB)`, `trace_id (VARCHAR(128))`, `created_at (TIMESTAMPTZ)`.
- **`catalog.outbox`:** `id (UUID PK)`, `event_type (VARCHAR(100))`, `aggregate_id (UUID)`, `payload (JSONB)`, `published_at (TIMESTAMPTZ NULL)`, `created_at (TIMESTAMPTZ)`.
- **Concurrencia:** Las operaciones mutadoras (`publish`, `cancel`, `add_section`, `update_section`, `delete_section`, `update_event`) adquieren `SELECT ... FOR UPDATE` sobre la fila de `catalog.events` dentro de la misma transacción antes de validar estado e invariantes, eliminando carreras como `publish` simultáneo con `add_section` o doble `publish`.
- **Permisos de `catalog_svc`:** `REVOKE ALL ON SCHEMA public`, `GRANT USAGE ON SCHEMA catalog`, `GRANT SELECT, INSERT, UPDATE, DELETE ON catalog.events, catalog.inventory_sections, catalog.seats TO catalog_svc`, `REVOKE ALL ON catalog.audit_log FROM catalog_svc`, `GRANT SELECT, INSERT ON catalog.audit_log TO catalog_svc`, `GRANT SELECT, INSERT, UPDATE ON catalog.outbox TO catalog_svc`.

### 4. Gateway: precedencia de rutas, path normalizado y auth opcional
- **Precedencia en `route_table.py`:** `GET /events/mine` (protegida: `admin`, `event_owner`) se declara **antes** de `GET /events/{event_id}` (pública). También se registra `DELETE /events/{event_id}/sections/{section_id}` (protegida: `admin`, `event_owner`).
- **Path normalizado en `proxy.py`:** `forward_to_upstream` reenvía `normalize_path(request.url.path)` en lugar de `request.url.path` crudo, evitando que `GET /events/` genere un `307 Temporary Redirect` hacia `http://catalog:8002/events`.
- **Auth opcional en rutas públicas:** El Gateway reenvía `Authorization` si está presente (sin rechazar si es inválido en rutas públicas). En Catalog, `get_optional_actor` valida el token y, ante token ausente o inválido, retorna `None` (anónimo) sin lanzar `401`.
- **Orden estricto de errores en Catalog:** `401 UNAUTHENTICATED` → `403 FORBIDDEN_ROLE` → `404 EVENT_NOT_FOUND / SECTION_NOT_FOUND` → `403 FORBIDDEN_OWNERSHIP` → `409` (estado/unicidad/inmutabilidad) → `422` (`VALIDATION_ERROR` / `EVENT_NOT_PUBLISHABLE` / `SEAT_LIMIT_EXCEEDED` / `SECTION_NOT_NUMBERED`).

### 5. Diagramas de Secuencia (Mermaid)

#### Flujo 1: Creación de evento mixto, publicación (con lock + outbox + audit) y consulta pública
```mermaid
sequenceDiagram
    actor Owner as Event Owner
    actor Client as Cliente Anónimo
    participant GW as API Gateway
    participant CAT as Catalog Service
    participant DB as PostgreSQL (catalog)

    Owner->>GW: POST /events (Bearer JWT event_owner)
    GW->>GW: Valida JWT ES256 (JWKS) + RBAC (event_owner)
    GW->>CAT: POST /events (path normalizado, Authorization, X-Request-ID, traceparent)
    CAT->>CAT: Valida JWT localmente + owner_id = sub
    CAT->>DB: INSERT catalog.events (status=DRAFT)
    DB-->>CAT: Event
    CAT-->>GW: 201 Created
    GW-->>Owner: 201 Created (+ X-Request-ID, log JSON)

    Owner->>GW: POST /events/{id}/sections (NUMBERED por filas + GENERAL)
    GW->>CAT: Forward request
    CAT->>DB: SELECT event FOR UPDATE -> valida ownership + DRAFT
    CAT->>DB: INSERT inventory_sections + bulk INSERT seats
    CAT-->>GW: 201 Created
    GW-->>Owner: 201 Created

    Owner->>GW: POST /events/{id}/publish
    GW->>CAT: Forward request
    CAT->>DB: SELECT event FOR UPDATE -> valida ownership + >=1 sección + starts_at > now
    CAT->>DB: UPDATE status=PUBLISHED + INSERT audit_log + INSERT outbox(catalog.event.published.v1)
    CAT-->>GW: 200 OK
    GW-->>Owner: 200 OK

    Client->>GW: GET /events/{id}/sections/{sec_id}/seats (sin token)
    GW->>GW: Ruta pública -> pasa sin JWT
    GW->>CAT: GET /events/{id}/sections/{sec_id}/seats
    CAT->>DB: SELECT event (PUBLISHED) + seats ordenados
    CAT-->>GW: 200 OK (mapa de asientos)
    GW-->>Client: 200 OK
```

#### Flujo 2: Defensa en profundidad — Edición ajena por otro Event Owner (403) y borrador con auth opcional
```mermaid
sequenceDiagram
    actor OwnerB as Event Owner B (sub=owner-2)
    participant GW as API Gateway
    participant CAT as Catalog Service
    participant DB as PostgreSQL (catalog)

    OwnerB->>GW: PATCH /events/{id_de_owner_1} (Bearer JWT owner-2)
    GW->>GW: Valida JWT + RBAC (event_owner permitido)
    GW->>CAT: PATCH /events/{id_de_owner_1} (sin X-User-*)
    CAT->>CAT: Valida JWT -> actor(sub=owner-2, role=event_owner)
    CAT->>DB: SELECT event FOR UPDATE
    DB-->>CAT: Event(owner_id=owner-1)
    CAT->>CAT: owner_id != actor.sub y role != admin -> ForbiddenOwnershipError
    CAT-->>GW: 403 FORBIDDEN_OWNERSHIP
    GW-->>OwnerB: 403 FORBIDDEN_OWNERSHIP (log JSON outcome=AUTH_FAILED)
```

#### Flujo 3: Integración asincrónica diferida vía `catalog.outbox` (Etapas I–II)
```mermaid
sequenceDiagram
    participant CAT as Catalog Service
    participant OUT as catalog.outbox (PostgreSQL)
    participant RMQ as RabbitMQ (relay en 03-ticketing)
    participant TKT as Ticketing Service
    participant RED as Redis Cache (Etapa II)

    CAT->>OUT: INSERT atómico (catalog.event.published.v1 / capacity_changed.v1 / cancelled.v1)
    Note over OUT,RMQ: En 03-ticketing / Etapa II el relay publica y marca published_at:
    OUT-->>RMQ: Publish versioned event
    RMQ-->>TKT: Sincroniza inventario vendible / cancelaciones
    RMQ-->>RED: Invalida caché de catálogo
```

## Risks / Trade-offs

- **[Duplicación controlada de `JWKSVerifier`]** → Mitigación: mantener una implementación mínima y compacta en `catalog_app` para no disparar el umbral de duplicación de SonarCloud; extraer a `src/backend/shared/` cuando `03-ticketing` requiera un tercer verificador.
- **[Ajuste de capacidad `GENERAL` sin conocimiento de `held + sold` antes de `03-ticketing`]** → Mitigación: el dominio expone `min_required_capacity: int = 0` y emite `catalog.section.capacity_changed.v1` en `catalog.outbox`; se documenta como limitación temporal en `ADR 011` rev. 2.
- **[Generación de hasta 5000 asientos por sección]** → Mitigación: formato compacto por filas (`rows`) para no acercarse al límite de 1 MiB del Gateway y `bulk insert` en SQLAlchemy dentro de una única transacción.
- **[Flakiness en tests de integración sobre PostgreSQL compartido]** → Mitigación: cada test usa sufijos UUID únicos en títulos/ciudades o limpia sus registros creados, y se prueba `alembic upgrade head` + `downgrade base` + `upgrade head` de forma aislada.

## Migration Plan

1. Configurar `CATALOG_DATABASE_MIGRATION_URL`, `CATALOG_DATABASE_URL`, `CATALOG_DB_PASSWORD`, `CATALOG_SERVICE_URL` e `IDENTITY_SERVICE_URL` en `docker-compose.yml`, `.env.example` y `.github/workflows/pr-pipeline.yml`.
2. El contenedor `catalog` ejecuta `alembic upgrade head && python -m uvicorn catalog_app.main:app --host 0.0.0.0 --port 8002`, donde `alembic/env.py` crea y commitea el esquema `catalog` antes de correr `0001_initial_catalog_schema` con `version_table_schema="catalog"`.
3. Rollback: `alembic downgrade base` revoca permisos de `catalog_svc` y elimina `outbox`, `audit_log`, `seats`, `inventory_sections` y `events` sin tocar el esquema `identity`.

# Proposal

## Why

Una vez resueltos el Identity Service y el API Gateway con JWT/RBAC (`01-auth-gateway`), la plataforma necesita el Bounded Context de **Catálogo de Eventos** para que administradores y `event_owner` puedan definir eventos, sus sedes/participantes y su estructura de inventario base (secciones numeradas con mapa de asientos y zonas generales por capacidad) antes de habilitar las ventas transaccionales en `03-ticketing`.

## What Changes

- **Actualización previa de ADRs estructurales (`ADR 001` rev. 3, `ADR 011` rev. 2 y nota en `ADR 002` rev. 2)**: formalizar que **Catalog** es fuente de verdad de la definición de eventos, secciones (`NUMBERED` y `GENERAL`), layout de asientos y capacidad configurada, mientras **Ticketing** (`03-ticketing`) es dueño exclusivo del estado transaccional de ventas (`seat_allocation`, `zone_hold`, `orders`, `tickets`), integrándose vía eventos versionados en `catalog.outbox`.
- **Contrato OpenAPI 3.1 (`docs/api/catalog.openapi.yaml`)**: especificación contract-first de endpoints públicos (con autenticación opcional para que `owner`/`admin` inspeccionen sus borradores) y endpoints de gestión de eventos, secciones, asientos y ciclo de vida (`DRAFT` → `PUBLISHED` → `CANCELLED`).
- **Nuevo microservicio Catalog (`src/backend/catalog/catalog_app/`)**: Arquitectura Hexagonal (`domain`, `application`, `infrastructure`) con FastAPI, SQLAlchemy 2 async / SQLModel, migraciones Alembic propias (`version_table_schema="catalog"`), `Dockerfile`, `README.md` y servicio `catalog` en `docker-compose.yml` (puerto interno `8002`, sin exposición directa al host).
- **Aislamiento Database-per-Service, Auditoría y Outbox (ADR 001 / ADR 005)**:
  - Esquema lógico `catalog` en PostgreSQL y rol de mínimo privilegio `catalog_svc` sin acceso a `identity` ni `public`, con `CREATE SCHEMA IF NOT EXISTS catalog` + `commit()` explícito en `alembic/env.py`.
  - Tabla `catalog.audit_log` append-only (`SELECT, INSERT` únicamente para `catalog_svc`) registrando publicación, cancelación, ajustes de capacidad y ediciones de `admin` sobre eventos ajenos.
  - Tabla `catalog.outbox` para persistir atómicamente eventos de dominio (`catalog.event.published.v1`, `catalog.section.capacity_changed.v1`, `catalog.event.cancelled.v1`) listos para el relay RabbitMQ en `03-ticketing` / Etapa II.
- **Modelo de eventos e inventario acorde a ADR 011 rev. 2**:
  - Entidades de dominio: `Event` (con `venue` embebido y lista de `participants` embebida en Etapa I), `InventorySection` (`NUMBERED` | `GENERAL`, `price_cents`, `currency`, `capacity`, `max_per_order`) y `Seat` (generado por definición de filas con límite de 5000 asientos por sección).
  - Máquina de estados explícita (`DRAFT -> PUBLISHED`, `DRAFT -> CANCELLED`, `PUBLISHED -> CANCELLED`), edición restringida en `PUBLISHED`, eliminación de secciones permitida solo en `DRAFT`, congelamiento de layout numerado tras publicar y serialización de concurrencia con `SELECT ... FOR UPDATE`.
  - Validación local de JWT ES256 vía copia mínima dedicada de `JWKSVerifier` en `catalog_app` (defensa en profundidad, ADR 010), ignorando headers `X-User-*`.
- **Integración en API Gateway (`src/backend/gateway/gateway_app/`)**:
  - Alta de rutas de catálogo en `route_table.py` (con precedencia de `GET /events/mine` sobre `GET /events/{event_id}` y soporte de `DELETE /events/{event_id}/sections/{section_id}` solo para `event_owner`/`admin`).
  - Registro del upstream `catalog` (`CATALOG_SERVICE_URL`) en `HttpxUpstreamProxy` y reenvío de path normalizado en `proxy.py` para evitar redirects 307 con hosts internos.
- **Calidad, Testing y Colección Bruno**: contratos `import-linter` (capas de `catalog_app` + contrato `independence` entre `gateway_app`, `identity_app` y `catalog_app`), actualización de CI (`.github/workflows/pr-pipeline.yml`), tests TDD con `pytest` (unitarios de dominio puro, API, integración Postgres real con aislamiento bidireccional/concurrencia/downgrade y E2E Gateway ↔ Identity ↔ Catalog) y colección Bruno en `bruno/02-catalog-events/`.

## Capabilities

### New Capabilities
- `catalog-events`: Gestión del ciclo de vida de eventos (`DRAFT`, `PUBLISHED`, `CANCELLED`), metadatos (venue y participantes embebidos, fechas UTC), control de ownership por `event_owner`/`admin`, edición restringida en eventos publicados, auditoría append-only, outbox de eventos de dominio y consulta pública/autenticada con paginación y filtros.
- `catalog-inventory`: Definición, modificación y eliminación en `DRAFT` de secciones de inventario por evento según ADR 011 (`NUMBERED` con generador por filas y límite de 5000 asientos; `GENERAL` con capacidad y moneda/precio), consulta del mapa de asientos, inmutabilidad del layout numerado tras publicar y ajuste controlado de capacidad en zonas generales.

### Modified Capabilities
- `gateway-rbac`: Incorporación de rutas de lectura pública y escritura protegida (`event_owner`, `admin`, incluyendo `DELETE` de secciones en borrador) para `/events/*` en la tabla declarativa de rutas, normalización del path reenviado y proxy seguro hacia el upstream `catalog`.

## Impact

- **Nuevo código**: `src/backend/catalog/` (`catalog_app/`, `alembic/`, `Dockerfile`, `requirements.txt`, `README.md`), `docs/api/catalog.openapi.yaml`, `src/backend/tests/catalog/`, `src/backend/tests/e2e/test_gateway_catalog_e2e.py`, `bruno/02-catalog-events/`.
- **Código modificado**: `src/backend/gateway/gateway_app/infrastructure/route_table.py`, `src/backend/gateway/gateway_app/infrastructure/adapters/identity_proxy.py`, `src/backend/gateway/gateway_app/infrastructure/api/routes/proxy.py`, `docker-compose.yml`, `.env.example`, `pyproject.toml`, `sonar-project.properties`, `.github/workflows/pr-pipeline.yml`, `src/backend/requirements.txt`.
- **Documentación**: actualización de `docs/adr/001-Arquitectura base de microservicios.md` (rev. 3), `docs/adr/011-Modelo de inventario numerado y no numerado.md` (rev. 2) y nota de alineación en `docs/adr/002-Prevención de doble venta (idempotencia y concurrencia).md`.
- **Dependencias**: reutiliza el stack ya aprobado (Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 async / SQLModel, Alembic, PyJWT + cryptography, httpx).

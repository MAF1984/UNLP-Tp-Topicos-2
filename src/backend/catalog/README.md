# Catalog Service (`catalog_app`)

Microservicio responsable del **Bounded Context de Catálogo de Eventos** (Etapa I — `02-catalog-events`, ADR 001 rev. 3, ADR 010 rev. 3, ADR 011 rev. 2).

## Responsabilidades
- Gestión del ciclo de vida de eventos (`DRAFT -> PUBLISHED -> CANCELLED`) con metadatos de sede y participantes embebidos.
- Definición de inventario base: secciones `NUMBERED` (generador por filas hasta 5000 asientos) y `GENERAL` (capacidad y precio/moneda).
- Control de acceso en profundidad: validación local de JWT ES256 vía JWKS (`IDENTITY_SERVICE_URL`) + ownership (`event_owner` solo propios; `admin` cualquiera).
- Publicación de eventos de dominio: relay de `catalog.outbox` a RabbitMQ (`catalog.event.published.v1`, `cancelled`, `updated` y `catalog.section.capacity_changed.v1`; contrato en el ADR 014), activo con `CATALOG_BACKGROUND_ENABLED=true`, con *publisher confirms* y `mandatory=True` (un mensaje no ruteable queda pendiente con `last_error = 'UNROUTABLE: …'`).
- Persistencia aislada en esquema `catalog` con rol de mínimo privilegio `catalog_svc`, auditoría append-only (`catalog.audit_log`) y outbox (`catalog.outbox`).

## Ejecución
Se levanta junto al resto del stack mediante Docker Compose (puerto interno `8002`, accesible solo a través del API Gateway en `http://localhost:8000`):

```bash
docker compose up -d --build catalog gateway
```

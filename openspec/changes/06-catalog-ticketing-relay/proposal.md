# Proposal

## Why

Catalog ya registra `catalog.event.published.v1`, `catalog.event.cancelled.v1` y `catalog.section.capacity_changed.v1` en `catalog.outbox`, pero nadie los publica: no hay relay, ni `aio-pika` en Catalog, ni tareas de fondo. Ticketing, por su lado, no consume nada de Catalog: su inventario (`inventory_section`, `seat`, `zone_inventory`) se carga a mano con `catalog_seed_fake` / `scripts/seed_catalog.py`, que además esperan **otra forma de payload** que la que Catalog emite (`currency`, `limits`, `sections[].type`, `price_minor`, `seats[]` frente a `section_type`, `price_cents`, sin asientos). Hoy un evento publicado por el owner no se puede vender sin intervención manual, y la Etapa II (Recommendation, ADR 007; caché con invalidación reactiva, ADR 004) depende de que esos eventos circulen por el broker con un contrato estable y compartido.

Este change cierra el circuito Catalog → RabbitMQ → Ticketing, fija el contrato de los eventos de Catalog (también para Recommendation, acordado con Mariano) y agrega las dos lecturas que faltan para operar la venta: disponibilidad por evento y listado de órdenes propias.

## What Changes

- **Relay del outbox de Catalog** (nuevo `OutboxRelay` + `RabbitMQPublisher` + `BackgroundTasks` en `catalog_app`, mismo patrón que Ticketing y Payments): publica en el exchange topic durable `ticketera.events` (`EVENTS_EXCHANGE`), routing key = nombre del evento, envelope `{message_id, type, version, occurred_at, trace_id, aggregate_id, payload}`, mensajes persistentes, publisher confirms, `mandatory=True` (un mensaje no ruteable no se marca como publicado y se reintenta) y header `x-trace-id`. Se activa con `CATALOG_BACKGROUND_ENABLED`; si RabbitMQ no está, Catalog sigue atendiendo HTTP y reintenta la conexión cada 5 s.
- **Migración de `catalog.outbox`** (expand-only): se agregan `seq` (identidad, orden del relay), `trace_id`, `attempts` y `last_error`, y el índice parcial de pendientes, para igualar el outbox de Ticketing y Payments.
- **Contrato enriquecido de eventos de Catalog (v1, aditivo)**:
  - `catalog.event.published.v1` y `catalog.event.cancelled.v1` incorporan `title`, `category`, `owner_id`, `participants`, `starts_at` y `status` (contrato con Recommendation, ADR 007). `published` suma además los asientos de cada sección `NUMBERED` (`seats[{seat_id,row,number}]`) para que Ticketing pueda materializar el inventario sin llamar a Catalog.
  - `catalog.section.capacity_changed.v1` se publica tal cual está hoy.
  - **Nuevo** `catalog.event.updated.v1` (se incluye porque un evento `PUBLISHED` conserva editables `title`, `description`, `category` y `participants`; sin este evento Recommendation y la caché del ADR 004 quedarían desactualizados).
- **Consumidor idempotente en Ticketing** (cola propia `ticketing.catalog-events`, bindings `catalog.event.#` **y** `catalog.section.#`, con inbox, espera por intento y DLQ como `ticketing.payments-events`): proyecta published → `event_sale`, `inventory_section`, `seat`, `zone_inventory`; cancelled → el evento deja de venderse; capacity_changed → ajusta el cupo de la zona; updated → se deduplica y se ignora (Ticketing no proyecta metadatos). Reemplaza al puente manual: se eliminan `catalog_seed_fake.py`, `scripts/seed_catalog.py` y el JSON de ejemplo, y `scripts/e2e_checkout.sh` pasa a publicar por la API de Catalog.
- **Alineación del contrato (decisión D2 del design):** se versiona el payload v1 enriquecido **desde Catalog** y se adapta el consumidor de Ticketing con una capa anticorrupción (`price_cents` → `price_minor`, `section_type` → `type`, moneda por sección). Los campos `limits` y `hold_ttl_seconds` del D3 de `03-ticketing-checkout` dejan de ser parte del contrato: son configuración de Ticketing.
- **Lecturas nuevas en Ticketing**: `GET /events/{event_id}/availability` (público, informativo) y `GET /orders` paginado (solo `client`, solo órdenes propias). El Gateway las enruta a `ticketing`.
- **Nuevo error de venta**: `POST /holds` sobre un evento cancelado responde 409 `EVENT_NOT_ON_SALE`.
- **Degradación controlada**: con RabbitMQ caído, Catalog publica/cancela/edita con normalidad (los eventos quedan en el outbox y salen al volver el broker, en orden) y Ticketing sigue vendiendo con el inventario ya proyectado.
- **Tests**: TDD con tests de contrato de cada evento (un validador compartido por los tests del productor y del consumidor), de idempotencia (3 entregas, un efecto), de reordenamiento, de degradación y de tamaño (5000 asientos por sección).
- Sin cambios **BREAKING** hacia clientes HTTP. Sí es un cambio de contrato de eventos (aditivo para `published`/`cancelled`; no hay consumidores previos en producción).

### Documentos de arquitectura (regla de `config.yaml`: decisión estructural ⇒ ADR)

- **ADR 014 (nuevo)** — Contrato de eventos de Catalog y su consumo: payload enriquecido, política de versionado aditivo, `catalog.event.updated.v1`, regla de orden/obsolescencia por `occurred_at`, y reglas de tamaño.
- **ADR 009 (actualizar)** — el relay por polling "se conecta al broker cuando aparece el primer consumidor": ahora también lo hace Catalog (replicado por servicio, sin librería compartida).
- **ADR 011 (actualizar rev. 3)** — se retira la "limitación temporal de Etapa I"; `zone_inventory` se sincroniza por evento y se fija la política de reducción de capacidad por debajo de `held + sold`.
- **ADR 004 (nota)** — `catalog.event.updated.v1` es el evento `event.updated` que invalida el detalle cacheado (Etapa II).
- **ADR 007 (nota)** — contrato confirmado de `published`/`cancelled` para Recommendation.

## Capabilities

### New Capabilities

- `catalog-event-relay`: publicación confiable del outbox de Catalog en RabbitMQ (topología, envelope, reintentos, degradación) y contrato versionado de los eventos de Catalog.
- `ticketing-catalog-sync`: consumo idempotente de los eventos de Catalog en Ticketing (inbox, reordenamiento, reintento/DLQ) y proyección local del inventario y del estado de venta del evento.
- `ticketing-availability`: lectura informativa de disponibilidad por evento y sección.

### Modified Capabilities

- `catalog-events`: el requisito de ciclo de vida/outbox pasa a exigir el payload enriquecido de `published` y `cancelled` y el nuevo `catalog.event.updated.v1`.
- `ticketing-orders-idempotency`: se agrega el listado paginado de órdenes propias (`GET /orders`).
- `ticketing-holds`: se agrega el rechazo de holds sobre eventos no vendibles (`EVENT_NOT_ON_SALE`).
- `gateway-rbac`: la tabla de rutas incorpora `GET /events/{event_id}/availability` (pública) y `GET /orders` (`client`).

## Impact

- **Código**: `src/backend/catalog/` (relay, publisher, topología, background, migración 0002 de outbox, requirements `aio-pika`, payloads en `event_service`/`inventory_service`); `src/backend/ticketing/` (consumidor, handler, repositorios de proyección, migración 0006 de `event_sale`, rutas de lectura, eliminación del seed); `src/backend/gateway/` (`route_table.py`); `docker-compose.yml` (variables `RABBITMQ_*`, `EVENTS_EXCHANGE`, `CATALOG_BACKGROUND_ENABLED` y `depends_on: rabbitmq` en `catalog`); `scripts/e2e_checkout.sh`; `docs/api/ticketing.openapi.yaml` y `docs/api/catalog.openapi.yaml`; `pyproject.toml` (limpieza de la excepción `catalog_seed_fake` y contratos `import-linter` para `aio_pika` en `catalog_app.domain`/`application`).
- **Bounded Contexts**: Catalog (productor del contrato), Ticketing (consumidor y dueño de la proyección de venta), y Recommendation (futuro consumidor, solo se fija el contrato). No hay JOINs ni acceso cruzado entre esquemas: la integración es únicamente por eventos (ADR 001).
- **Sistemas**: RabbitMQ (nueva cola quorum `ticketing.catalog-events` con sus esperas y DLQ; Catalog pasa a publicar en `ticketera.events`).
- **Datos**: migraciones expand-only (`catalog.outbox` y `ticketing.event_sale`); no hay datos previos que migrar en Ticketing (se siembra desde cero).
- **Fuera de alcance**: reembolsos por cancelación (ADR 008, Etapa III), caché Redis de disponibilidad (ADR 004, Etapa II), el servicio Recommendation en sí, y cualquier cambio a Payments.

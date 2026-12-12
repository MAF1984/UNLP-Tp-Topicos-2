# Design — 06-catalog-ticketing-relay

## Context

Ver `proposal.md` (Why) para la motivación. Estado verificado en el código de `Development`:

- **Catalog** escribe en `catalog.outbox` (`id`, `event_type`, `aggregate_id`, `payload`, `published_at`, `created_at`) dentro de la misma transacción del cambio, vía `OutboxPort.enqueue`. No hay relay, ni `aio-pika` en `requirements.txt`, ni tareas de fondo (`main.py` solo monta middleware y rutas). El outbox **no tiene** `trace_id`, `seq`, `attempts` ni `last_error`, que sí tienen los de Ticketing y Payments.
- **Payloads actuales.** `published`: `event_id`, `owner_id`, `published_at`, `sections[{section_id, name, section_type, price_cents, currency, capacity, max_per_order}]`, sin asientos. `cancelled`: `event_id`, `previous_status`, `cancelled_at`. `capacity_changed`: `event_id`, `section_id`, `previous_capacity`, `new_capacity`. `PATCH /events/{id}` sobre un evento `PUBLISHED` permite cambiar `title`, `description`, `category` y `participants` (solo fechas y venue son inmutables) y hoy **no** emite ningún evento.
- **Ticketing y Payments** ya implementan el patrón: `OutboxRelay` (polling, `FOR UPDATE SKIP LOCKED`), `RabbitMQPublisher` (publisher confirms), `BackgroundTasks` con `aio_pika.connect_robust` y reintento cada 5 s, topología con colas *quorum*, esperas clásicas por intento y DLQ, y consumidor con inbox en la misma transacción que el efecto. Ticketing solo declara y consume `ticketing.payments-events`; `BackgroundTasks` usa `TICKETING_CONSUMERS[0]` a mano.
- **Ticketing no tiene proyección de venta del evento.** Su inventario (`inventory_section`, `seat`, `zone_inventory`) se carga con `catalog_seed_fake` / `scripts/seed_catalog.py`, que esperan otra forma (`currency`, `limits`, `hold_ttl_seconds`, `sections[].type`, `price_minor`, `seats[]`). No existe la tabla `event_sale` que mencionaba el D4 original. `HOLD_TTL`, `MAX_SEATS_PER_ORDER` y `MAX_ZONE_QTY_PER_ORDER` son constantes del dominio de Ticketing.
- **Gateway** enruta `/events/**` a Catalog; `/holds` y `/orders` a Ticketing (`route_table.py`).
- Restricciones: ADR 001 (Database-per-Service, sin JOINs entre esquemas), ADR 009 (Outbox/inbox, DLQ), ADR 011 (el inventario base vive en Catalog; la disponibilidad vendible, en Ticketing), `config.yaml` (hexagonal con `import-linter`, TDD, diagramas Mermaid).

## Goals / Non-Goals

**Goals:**
- Que publicar un evento en Catalog deje al evento vendible en Ticketing, sin pasos manuales, con entrega *at-least-once* y efecto *exactly-once* (inbox).
- Un único contrato de eventos de Catalog, versionado y verificable por tests en ambos extremos, que también sirva a Recommendation.
- Que la caída de RabbitMQ no tumbe ni a Catalog ni a Ticketing.

**Non-Goals:**
- Reembolsos o compensaciones por cancelación de evento (ADR 008, Etapa III): este change solo detiene la venta nueva.
- Caché Redis de disponibilidad y de detalle (ADR 004, Etapa II) y el servicio Recommendation en sí.
- Una herramienta de reprocesamiento/replay de eventos ya publicados (ver Riesgos y Preguntas abiertas).
- Una librería compartida de mensajería: se replica por servicio, como ya hacen Ticketing y Payments.

## Decisions

### D1. Relay de Catalog: mismo patrón, replicado y hexagonal

```text
catalog_app/
├── application/
│   ├── ports.py            # + OutboxMessage, OutboxRelayStore (claim_pending, mark_published, record_failure),
│   │                       #   RelayUnitOfWork (async ctx manager), EventPublisher
│   └── outbox_relay.py     # OutboxRelay(uow_factory, publisher, now): run_once / run_forever (sin aio_pika)
└── infrastructure/
    ├── adapters/
    │   ├── rabbitmq_publisher.py   # publisher confirms, persistente, routing key = type, header x-trace-id
    │   └── rabbitmq_topology.py    # declare_exchange('ticketera.events', topic, durable) — sin colas propias
    ├── db/repositories.py          # PostgresOutboxRelayStore (FOR UPDATE SKIP LOCKED, orden por seq)
    └── background.py               # BackgroundTasks: connect_robust + reintento 5 s; CATALOG_BACKGROUND_ENABLED
```

- Catalog **no es consumidor**: solo declara el exchange (idempotente); no declara colas de nadie.
- **Publica con `mandatory=True`** (a diferencia de Ticketing y Payments, que publican sin `mandatory`): el adaptador convierte el retorno `basic.return` del broker (en `aio-pika`, el `DeliveryError` que levantan los publisher confirms) en `UnroutableEventError`, subtipo del error de publicación del puerto. El relay lo trata como cualquier falla: `record_failure` con `last_error = 'UNROUTABLE: <routing key>'`, no marca `published_at` y corta la corrida. Ver D14.
- El relay abre su propia sesión por corrida (no usa `get_db_session`, que es por request) y mantiene bloqueadas las filas reclamadas mientras publica. Ante la primera falla registra `attempts`/`last_error` y corta la corrida para conservar el orden.
- `main.py` agrega un `lifespan` que arranca/detiene `BackgroundTasks` **solo** si `CATALOG_BACKGROUND_ENABLED=true`; los tests de API siguen sin broker.
- `import-linter`: `catalog_app.domain` y `catalog_app.application` agregan `aio_pika` y `asyncpg` a sus módulos prohibidos.
- **Alternativa descartada:** extraer `OutboxRelay`/`RabbitMQPublisher` a `src/backend/shared/`. Ya hay dos copias y ahora serían tres, pero los tres servicios tienen puertos propios (`UnitOfWork` distinto) y el criterio de independencia del ADR 001 está verificado con `import-linter`; se mantiene la decisión de `03-ticketing-checkout` (D11) y se registra la deuda en Riesgos.

### D2. Alineación del contrato Catalog ↔ Ticketing (decisión)

**Decisión:** versionar el payload `v1` enriquecido **desde Catalog** (aditivo, sin renombrar lo que ya emite) y adaptar el consumidor de Ticketing con una capa anticorrupción (`catalog_contract.py` en `ticketing_app.application`), no al revés.

| Alternativa | Evaluación |
|---|---|
| **A. Catalog es la fuente; Ticketing adapta (elegida)** | Catalog ya emite `section_type`, `price_cents`, `currency` por sección, `max_per_order`; solo faltan metadatos y asientos. Ticketing traduce una sola vez en un adaptador. Recommendation recibe el mismo mensaje. Sin consumidores en producción: no rompe a nadie. |
| B. Catalog adopta la forma del D3 de Ticketing | Obliga a Catalog a emitir `limits` y `hold_ttl_seconds`, que son política de venta de Ticketing, no datos de Catalog; contamina el contrato y lo acopla al consumidor. Descartada. |
| C. Publicar un `.v2` con forma nueva | Innecesario: no existen consumidores de `.v1`, y los cambios son aditivos. Se reserva `.v2` para un cambio incompatible futuro. |

Mapeo que aplica la capa anticorrupción de Ticketing:

| Catalog (`published.v1`) | Ticketing (tabla / campo) | Nota |
|---|---|---|
| `event_id` | `event_sale.event_id`, `inventory_section.event_id` | |
| `status`, `occurred_at` (envelope) | `event_sale.status = ON_SALE`, `event_sale.last_event_at` | `PUBLISHED` → `ON_SALE` |
| `sections[].section_id` | `inventory_section.section_id`; `zone_inventory.zone_id` (GENERAL) | D4 de `03`: zona = sección |
| `sections[].section_type` | `inventory_section.type` | mismo vocabulario `NUMBERED`/`GENERAL` |
| `sections[].price_cents` | `inventory_section.price_minor` | misma unidad (centavos) |
| `sections[].currency` | `inventory_section.currency` | por sección, como hoy |
| `sections[].seats[]` (`seat_id`, `row`, `number`) | `seat` | solo `NUMBERED` |
| `sections[].capacity` | `zone_inventory.capacity = available` | solo `GENERAL`; en `NUMBERED` se ignora (= cantidad de asientos) |
| `sections[].max_per_order`, `name` | — | informativos; Ticketing sigue aplicando sus límites de dominio |
| `title`, `description`, `category`, `participants`, `owner_id`, `starts_at`, `venue_city` | — | no se proyectan (los usa Recommendation); `description` y `venue_city` son aditivos en `published` y `updated` |
| ~~`currency` (evento), `limits`, `hold_ttl_seconds`~~ del D3 | **se retiran del contrato** | `HOLD_TTL`, `MAX_SEATS_PER_ORDER` y `MAX_ZONE_QTY_PER_ORDER` siguen siendo configuración de Ticketing |

### D3. Tamaño del payload con asientos

Un asiento serializado `{"seat_id":"<uuid>","row":"A","number":1}` ocupa ≈ 66 B en JSON compacto (≈ 76 B con los separadores por defecto de `json.dumps`).

| Evento | Asientos | Tamaño aprox. |
|---|---|---|
| 1 sección `NUMBERED` al máximo | 5.000 | ≈ 330 KB |
| 4 secciones al máximo | 20.000 | ≈ 1,5 MB (medido: 1.495.731 B) |

Está muy por debajo del máximo por defecto de RabbitMQ (`max_message_size` = 128 MiB). Decisiones: (1) el relay serializa con `separators=(",", ":")`; (2) un test fija un techo de 2 MiB para 4 secciones de 5.000 asientos (spec `catalog-event-relay`) y falla si el contrato crece; (3) Catalog registra un log `WARNING` si un payload supera 1 MiB; (4) el consumidor inserta los asientos con `unnest` por lotes de 5.000 filas dentro de **una** transacción (los ≈ 20.000 inserts caben en una sola sentencia por sección, sin N+1).

**Alternativas descartadas:** (a) partir el layout en un evento por sección (`catalog.section.layout_published.v1`): añade estados parciales de proyección y reordenamiento sin necesidad a esta escala; (b) mandar filas × cantidad en vez de la lista de asientos: **evaluado contra el código y descartado por ahora**. Catalog no persiste el layout por filas: `RowSpec` (`row_label`, `count`, `start_number`, `coord_y`) solo existe en la solicitud de creación y en memoria; en la base solo quedan los asientos individuales (`catalog.seats`: `row_label`, `seat_number`, `coord_x`, `coord_y`), y los `seat_id` se generan con `uuid4()` en `_generate_seats`, así que no son derivables de (sección, fila, número). Agrupar `{row, seats:[[seat_id, number]]}` solo evita repetir la etiqueta de fila (≈ 10–15 %), no cambia el orden de magnitud. **Follow-up** (fuera de este change): hacer determinísticos los `seat_id` (por ejemplo `uuid5(section_id, f"{row}:{number}")`) y persistir el `RowSpec` por sección permitiría mandar `rows[{row_label, count, start_number}]` y que Ticketing regenere los asientos; exige un cambio compatible del modelo de Catalog y una migración de los asientos ya creados, y un `.v2` o un campo aditivo `layout` en `published`. **Costo aceptado:** Recommendation recibe también los asientos que no usa; si el tamaño pasara a ser un problema, la salida es (a), que es un cambio aditivo (ver Preguntas abiertas).

### D4. `catalog.outbox`: migración expand-only (Alembic 0002 de Catalog)

Se agregan `seq bigint GENERATED ALWAYS AS IDENTITY`, `trace_id text NULL`, `attempts integer NOT NULL DEFAULT 0` y `last_error text NULL`, más el índice parcial `ix_catalog_outbox_unpublished ON catalog.outbox (seq) WHERE published_at IS NULL`. `catalog_svc` ya tiene `SELECT, INSERT, UPDATE` sobre `catalog.outbox`. `OutboxPort.enqueue` recibe un `trace_id` opcional (el que ya extrae `events.py` de `traceparent`/`X-Request-ID`); el relay genera uno (`uuid4().hex`) si es nulo.

**Filas previas.** Las filas sin publicar anteriores a la migración tienen el payload viejo, que no cumple el contrato v1 enriquecido y que Ticketing nunca recibió (se sembraba a mano). La migración las marca con `published_at = now()` y `last_error = 'pre-relay'`, para que el relay no inunde la DLQ de Ticketing con mensajes inválidos. Los eventos ya `PUBLISHED` en entornos de desarrollo se re-sincronizan recreando el volumen (`docker compose down -v`) o volviendo a publicar.

### D5. Payloads, `occurred_at` y `catalog.event.updated.v1`

- Catalog arma el snapshot del evento (`title`, `category`, `owner_id`, `participants`, `starts_at`, `status`) en una función única que usan `published`, `cancelled` y `updated`, para que los tres coincidan.
- `occurred_at` del envelope es `catalog.outbox.created_at` (la hora de alta). Como cada mutación toma `SELECT ... FOR UPDATE` sobre `catalog.events`, los eventos de un mismo evento tienen `created_at` estrictamente creciente; el relay los publica además por `seq`.
- **Se incluye `catalog.event.updated.v1`** porque se verificó que un evento `PUBLISHED` conserva editables `title`, `description`, `category` y `participants`. Sin él: (1) Recommendation (ADR 007) quedaría con categoría/participantes obsoletos, y (2) el ADR 004 define la invalidación del detalle cacheado con un evento `event.updated` que hoy no existe. Se emite solo si el evento está `PUBLISHED` y cambió al menos un campo, con `changed_fields` (el costo es una comparación de snapshots en `update_event`). Ticketing lo consume y lo ignora (D6) para que la cola no acumule mensajes sin ack y el contrato quede probado de punta a punta.

### D6. Consumidor de Ticketing

- **Cola:** `ConsumerSpec(queue="ticketing.catalog-events", bindings=["catalog.event.#", "catalog.section.#"])`. El binding pedido `catalog.event.#` **no alcanza**: `catalog.section.capacity_changed.v1` empieza con `catalog.section.`, no con `catalog.event.`, y no matchea; hace falta el segundo patrón.
- `declare_topology` ya itera los `ConsumerSpec`; `BackgroundTasks` deja de usar `TICKETING_CONSUMERS[0]` y arranca un `RabbitMQConsumer` por spec, cada uno con su handler (`payments` → `PaymentEventsHandler`, `catalog` → `CatalogEventsHandler`) y su nombre de inbox (`ticketing.catalog-events`).
- **Puertos (hexagonal):** `CatalogProjection` (en el `UnitOfWork`) con `get_event_sale`, `upsert_event_sale`, `project_sections`, `change_zone_capacity`. `CatalogEventsHandler` y el parser del contrato viven en `ticketing_app.application` sin imports de infraestructura; el adaptador PostgreSQL (`adapters/postgres/catalog_projection.py`) contiene el SQL.
- **Reglas del handler** (spec `ticketing-catalog-sync`):
  - `published`: si el `event_sale` existe con `last_event_at >= occurred_at`, ignora; si no, inserta/actualiza `event_sale` (`ON_SALE`), secciones (`ON CONFLICT DO NOTHING`), asientos por lotes con `unnest` y zonas (`ON CONFLICT DO NOTHING`).
  - `cancelled`: `event_sale` pasa a `CANCELLED` si `occurred_at` es mayor al guardado; si no existe, lo crea en `CANCELLED` sin inventario.
  - `capacity_changed`: si la sección no está proyectada lanza `SectionNotProjected` (transitoria: reintento con backoff, 5 intentos ≈ 15 s de margen); si está, aplica D8.
  - `updated`: no hace nada (el inbox ya lo registró).
- Un payload que no cumple el contrato lanza `InvalidCatalogEvent`; sigue el camino normal de reintento y DLQ (no se descarta en silencio).

### D7. Reordenamiento: `last_event_at` y `capacity_event_at`

Las colas de espera por intento reordenan reentregas. Para que un mensaje atrasado nunca revierta un estado más nuevo: `event_sale.last_event_at` guarda el `occurred_at` del último evento de estado aplicado (published/cancelled) y `zone_inventory.capacity_event_at` el del último `capacity_changed`; se aplican solo mensajes más nuevos. Es idempotente y no necesita número de versión por agregado (ADR 009 lo permite: el orden global no se garantiza).

### D8. Reducción de capacidad por debajo de `held + sold` (ADR 011 rev. 3)

El evento llega después de que Catalog ya aceptó el cambio (`min_required_capacity = 0`, la "limitación temporal" de ADR 011 rev. 2), así que Ticketing no puede rechazarlo. **Decisión:** aplicar `capacity = GREATEST(new, held+sold)` y `available = capacity - (held+sold)` en una sola sentencia `UPDATE`, usando que el invariante `capacity = available + held + sold` da `held+sold = capacity - available` sin contar holds, y registrar un `WARNING`. Mantiene el invariante y nunca deja `available < 0` (el `CHECK ck_zone_available`). **Alternativa descartada:** compensación con un evento de vuelta a Catalog; se difiere (Preguntas abiertas) porque requiere que Catalog consuma eventos.

### D9. `event_sale` y rechazo de ventas sobre eventos cancelados

Nueva tabla (migración 0006 de Ticketing): `event_sale(event_id uuid PK, status text CHECK IN ('ON_SALE','CANCELLED'), last_event_at timestamptz NOT NULL, updated_at timestamptz NOT NULL)`; y la columna `zone_inventory.capacity_event_at timestamptz NULL`. `HoldService.create_hold` consulta `CatalogProjection.get_event_sale` y lanza `EventNotOnSale` (409 `EVENT_NOT_ON_SALE`) **solo** si existe la fila y está `CANCELLED`. Si no existe, el comportamiento actual (404 `SEAT_NOT_FOUND` / `ZONE_NOT_FOUND`) no cambia: así los tests existentes que siembran inventario con SQL directo no necesitan `event_sale`. Un evento cancelado no borra datos: los holds siguen su expiración (D12 de `03`) y las órdenes `PAID` quedan como están.

### D10. Lecturas en Ticketing

- **`GET /events/{event_id}/availability`** (público): una consulta por modalidad sobre el esquema `ticketing`, sin JOIN con otros esquemas. `NUMBERED`: `count(seat)` y `count(*) FILTER (WHERE a.status = 'SOLD' OR (a.status = 'HELD' AND a.held_until > :now))` contra `seat_allocation` (usa `uq_seat_active`); `GENERAL`: `zone_inventory.available + COALESCE(SUM(qty) FILTER (zone_hold HELD con held_until <= :now), 0)` (misma lógica de D5 de `03`: la corrección no depende del job de expiración). `include=seats` agrega `unavailable_seat_ids`. Sin `event_sale` → 404 `EVENT_NOT_FOUND`. No usa caché: el cacheo de 5 s del ADR 004 es de la Etapa II.
- **`GET /orders`**: `OrderRepository.list_by_user(user_id, status, page, page_size)` con `COUNT(*)` y `ORDER BY created_at DESC, order_id DESC`, uniendo `hold` (mismo esquema) para devolver `event_id`. Índice nuevo `ix_orders_user_created ON orders (user_id, created_at DESC, order_id DESC)` en la migración 0006. Paginación por `OFFSET` (consistente con Catalog); la paginación por cursor queda para si hubiese volumen.
- **Gateway:** dos filas en `route_table.py`. El matcheo es por segmentos, así que `/events/{event_id}/availability` no choca con `/events/{event_id}` ni con `/events/{event_id}/sections`; un test de tabla lo fija.
- **Contratos:** se actualizan `docs/api/ticketing.openapi.yaml` (los dos endpoints y `EVENT_NOT_ON_SALE`, `EVENT_NOT_FOUND`) y `docs/api/catalog.openapi.yaml` (payloads en descripción), con los tests de contrato existentes (`test_openapi_contract.py`).

### D14. Publicación `mandatory`: sin pérdida por orden de arranque

**Problema.** Un exchange topic descarta los mensajes sin cola enlazada y el broker igual los confirma; con el relay actual quedarían marcados como publicados y Ticketing nunca los vería si Catalog arranca (o publica) antes de que exista `ticketing.catalog-events`. **Decisión:** el relay de Catalog publica con `mandatory=True` y publisher confirms. Si el broker devuelve el mensaje como no ruteable, la fila no se marca, suma `attempts`, guarda `last_error = 'UNROUTABLE: <routing key>'` y se reintenta. Esto reemplaza la mitigación por orden de arranque del borrador anterior: ya no hay `depends_on: ticketing` en Compose ni el orden Ticketing → Catalog es un requisito de corrección.

**Reintento: se usa el existente, que es de cadencia fija.** El relay del patrón (Ticketing/Payments) reintenta en la corrida siguiente cada `OUTBOX_RELAY_INTERVAL_S` (1 s), sin backoff exponencial; el backoff exponencial con jitter del ADR 009 y D9 de `03` pertenece al **consumidor** (colas de espera) y la reconexión al broker es cada 5 s. Catalog replica ese comportamiento sin agregar un backoff propio del outbox. El costo es un `WARNING` por segundo mientras no haya cola enlazada; se acepta porque el estado es transitorio y visible (`attempts`/`last_error`).

**Alcance y límites.**
- Solo cubre el caso "ninguna cola enlazada a esa routing key". No cubre a un consumidor que se suma tarde y necesita eventos históricos (Recommendation): eso sigue siendo el replay de Preguntas abiertas.
- **Bloqueo en cabeza de línea:** como el relay conserva el orden y corta en la primera falla, un evento no ruteable detiene a los que le siguen. Es lo buscado mientras Ticketing arranca, pero implica que un tipo de evento sin ningún binding bloquea todo el outbox. Hoy `catalog.event.#` y `catalog.section.#` de Ticketing cubren los cuatro eventos de Catalog; un evento nuevo debe incluirse en algún binding antes de emitirse (se verifica con un test de topología).
- Ticketing y Payments **no** cambian: siguen sin `mandatory` (D9 de `03`), porque sus eventos pueden no tener consumidores sin que sea un error.
- Es un comportamiento de `aio-pika` que se verificó empíricamente (tarea 3.3, test de integración contra el RabbitMQ del Compose): con publisher confirms y `mandatory=True` **no alcanza**; el canal debe abrirse con `connection.channel(publisher_confirms=True, on_return_raises=True)`. Sin `on_return_raises`, `aio-pika` descarta el `basic.return` y `publish` retorna normalmente, de modo que el mensaje no ruteable se marcaría como publicado. Con la opción activa, el `basic.return` levanta `DeliveryError`, que `RabbitMQPublisher` convierte en `UnroutableEventError`. `BackgroundTasks` abre el canal así y el publicador lo documenta.

### D11. Degradación controlada

- **Catalog:** el outbox es transaccional, así que publicar/cancelar/editar nunca depende del broker; con RabbitMQ caído (o sin cola enlazada, D14) las filas quedan pendientes y `BackgroundTasks` reintenta la conexión cada 5 s. `/health` de Catalog no se vuelve rojo por el broker.
- **Ticketing:** vende con el inventario ya proyectado aunque el consumidor no tenga conexión; al volver, `connect_robust` retoma y la cola durable entrega lo acumulado.
- Pruebas: relay con `FakePublisher` que falla (orden y `attempts`), y la prueba de integración existente (`test_rabbitmq_integration.py`) extendida con parada/arranque de RabbitMQ.

### D12. Retiro de la siembra manual

Se eliminan `catalog_seed_fake.py`, `scripts/seed_catalog.py`, `scripts/catalog_event_sample.json`, `tests/ticketing/test_seed_catalog.py` (se reemplaza por tests del handler) y la excepción `E501` de `pyproject.toml`. `scripts/e2e_checkout.sh` (que hoy invoca `scripts.seed_catalog`) pasa a crear, dotar de secciones y publicar un evento por el Gateway y a esperar su proyección consultando `GET /events/{id}/availability`; `docs/mockups/E1-byteticket-mockups.md` deja de referenciar el script. Los tests que sembraban con el adaptador usan un helper de tests que invoca al handler real con un envelope de ejemplo (y quedan así probando el camino de producción).

### D13. Diagramas

**Flujo 1 — Publicación y venta (feliz):**

```mermaid
sequenceDiagram
    actor Owner as Event Owner
    participant GW as API Gateway
    participant CAT as Catalog
    participant COUT as catalog.outbox
    participant RMQ as RabbitMQ (ticketera.events)
    participant TQ as ticketing.catalog-events
    participant TKT as Ticketing
    participant TDB as PostgreSQL (ticketing)
    actor Client as Cliente

    Owner->>GW: POST /events/{id}/publish
    GW->>CAT: forward
    CAT->>COUT: tx: UPDATE events=PUBLISHED + INSERT outbox(published.v1 enriquecido) + audit
    CAT-->>Owner: 200
    loop cada 1 s (CATALOG_BACKGROUND_ENABLED)
        CAT->>COUT: SELECT pendientes FOR UPDATE SKIP LOCKED ORDER BY seq
        CAT->>RMQ: publish(catalog.event.published.v1, persistente, confirm)
        RMQ-->>CAT: confirm
        CAT->>COUT: UPDATE published_at
    end
    RMQ->>TQ: enruta por catalog.event.#
    TQ->>TKT: entrega (message_id, occurred_at)
    TKT->>TDB: tx: inbox(message_id) + event_sale ON_SALE + secciones + asientos (unnest) + zonas
    TKT->>TQ: ack
    Client->>GW: GET /events/{id}/availability
    GW->>TKT: forward (público)
    TKT->>TDB: conteos por sección (sin JOIN entre esquemas)
    TKT-->>Client: 200 {status: ON_SALE, sections[...]}
    Client->>GW: POST /holds
    GW->>TKT: forward
    TKT-->>Client: 201
```

**Flujo 2 — Fallas: broker caído, reentrega, fuera de orden y DLQ:**

```mermaid
sequenceDiagram
    participant CAT as Catalog (relay)
    participant COUT as catalog.outbox
    participant RMQ as RabbitMQ
    participant TKT as Ticketing (consumidor)
    participant W as ticketing.catalog-events.wait.N
    participant DLQ as ticketing.catalog-events.dlq

    Note over CAT,RMQ: Sin cola enlazada (Ticketing aún no declaró la suya)
    CAT->>RMQ: publish(mandatory=True) seq 7
    RMQ-->>CAT: basic.return (UNROUTABLE) + confirm
    CAT->>COUT: attempts+1, last_error=UNROUTABLE, published_at sigue nulo (corta: no publica el 8)
    Note over CAT,RMQ: Ticketing declara ticketing.catalog-events → el siguiente ciclo publica el 7 y el 8
    Note over CAT,RMQ: RabbitMQ caído
    CAT->>COUT: pendientes (seq 7, 8)
    CAT--xRMQ: publish seq 7 falla
    CAT->>COUT: attempts+1, last_error (corta: no publica el 8)
    loop cada 5 s
        CAT->>RMQ: connect_robust
    end
    Note over CAT,RMQ: RabbitMQ vuelve
    CAT->>RMQ: publish seq 7, luego seq 8 (con confirm)
    RMQ->>TKT: capacity_changed (occurred_at T2) llega ANTES que published (T1)
    TKT->>TKT: SectionNotProjected (transitoria)
    TKT->>W: reenvía con x-attempt=1, TTL 1 s ±25 %, ack del original
    RMQ->>TKT: published (T1)
    TKT->>TKT: tx: inbox + proyección (capacity_event_at = T1)
    W->>TKT: dead-letter de vuelta a la cola principal (capacity_changed)
    TKT->>TKT: tx: inbox + aplica capacity porque T2 > T1
    Note over TKT: mensaje inválido en los 5 intentos
    TKT->>DLQ: x-attempt=5, x-error + log ERROR (alerta)
    Note over RMQ,TKT: published reentregado 3 veces: inbox → un solo efecto
```

**Flujo 3 — Cancelación y rechazo de ventas nuevas:**

```mermaid
sequenceDiagram
    actor Owner as Event Owner
    participant CAT as Catalog
    participant RMQ as RabbitMQ
    participant TKT as Ticketing
    participant TDB as PostgreSQL (ticketing)
    actor Client as Cliente

    Owner->>CAT: POST /events/{id}/cancel
    CAT->>CAT: tx: CANCELLED + outbox(cancelled.v1: title, category, owner_id, participants, starts_at, status)
    CAT->>RMQ: relay publica catalog.event.cancelled.v1
    RMQ->>TKT: entrega
    TKT->>TDB: tx: inbox + event_sale=CANCELLED (si occurred_at es más nuevo)
    Client->>TKT: POST /holds (vía Gateway)
    TKT->>TDB: event_sale.status = CANCELLED
    TKT-->>Client: 409 EVENT_NOT_ON_SALE
    Note over TKT,TDB: holds vigentes expiran por D12 de 03; órdenes PAID sin cambios (reembolsos: ADR 008)
```

## Risks / Trade-offs

- **[Eventos publicados antes de que exista la cola de Ticketing]** → D14: publicación `mandatory=True`; un mensaje no ruteable no se marca como publicado y se reintenta, así que el orden de arranque deja de ser un requisito de corrección.
- **[Un evento no ruteable bloquea el outbox (cabeza de línea) y reintenta cada 1 s con `WARNING`]** → Es transitorio mientras Ticketing declara su cola; `attempts` y `last_error = 'UNROUTABLE'` lo hacen visible; un test de topología exige que los cuatro eventos de Catalog tengan binding. Un evento sin binding permanente es un error de diseño que debe corregirse, no descartarse.
- **[`mandatory` depende del comportamiento de `aio-pika` con confirms]** → Test de integración 3.3 contra el broker real.
- **[Consumidores que se suman tarde no reciben el histórico]** → Fuera de alcance; replay como follow-up (Preguntas abiertas).
- **[Payload de `published` de hasta ≈ 1,5 MB]** → D3: techo con test, `WARNING` por encima de 1 MiB, inserción por lotes con `unnest`.
- **[Triplicación del código del relay]** → Se mantiene el criterio de `03` (database-per-service, sin librería compartida); se evalúa extraer cuando Recommendation sea el cuarto consumidor. Los tests de contrato del outbox (`contract_outbox.py`) se reutilizan.
- **[Reducción de capacidad acotada silenciosamente]** → `WARNING` con `held+sold` y spec explícita; la validación síncrona queda como pregunta abierta.
- **[`published` reordenado tras `cancelled`]** → D7: `last_event_at` ignora lo más viejo.
- **[Un evento `updated`/`cancelled` mal formado para un evento no proyectado]** → `cancelled` tolera la ausencia de `event_sale`; `updated` no depende de la proyección.
- **[Carga de la transacción de proyección]** Una sola transacción con hasta ≈ 20.000 filas. → Lotes de 5.000 con `unnest`; medido en la tarea de rendimiento.

## Migration Plan

1. **Ticketing** (migración 0006 `event_sale`, `capacity_event_at`, índice de órdenes; nueva cola declarada al arrancar). Es retrocompatible: sin `event_sale` el comportamiento de holds no cambia. Desplegarlo antes evita reintentos de Catalog, pero ya no es necesario para no perder eventos (D14).
2. **Catalog** (migración 0002 del outbox; `aio-pika`; variables `RABBITMQ_*`, `EVENTS_EXCHANGE`, `CATALOG_BACKGROUND_ENABLED=true` en `docker-compose.yml`; `depends_on` de `rabbitmq`).
3. **Gateway** (dos filas nuevas en la tabla de rutas).
4. **Desarrollo:** recrear el volumen (`docker compose down -v`) o volver a publicar los eventos existentes para proyectarlos; `scripts/e2e_checkout.sh` ejercita el camino real.
5. **Rollback:** `CATALOG_BACKGROUND_ENABLED=false` detiene el relay sin perder eventos (quedan en el outbox); `alembic downgrade` de las migraciones nuevas es seguro porque solo agregan columnas, índices y una tabla. Revertir el Gateway quita las rutas nuevas sin efecto en las existentes.

## Open Questions

- ¿Hay que **reprocesar** (replay) eventos históricos para consumidores que se suman tarde (Recommendation, o Ticketing tras recrear su cola)? Hoy el único camino es volver a publicar. Se propone un follow-up (`POST /admin/events/{id}/republish` o un script), fuera de este change. (`mandatory`, D14, solo evita perder eventos cuando todavía no hay ninguna cola enlazada.)
- ¿`max_per_order` de Catalog debe pasar a limitar los holds de Ticketing? Hoy se transporta como dato informativo y Ticketing aplica sus constantes (6 asientos / 8 por zona). Cambiarlo es una decisión de producto con impacto en `ticketing-holds`.
- ¿Conviene validar `capacity >= held + sold` de forma **síncrona** (una llamada REST Catalog → Ticketing, que el ADR 001 permite) en vez de recortar en Ticketing? Se propone diferirlo; no cambia los specs de este change.
- Si el tamaño de `published` se vuelve un problema con Recommendation, ¿se parte el layout por sección (alternativa (a) de D3)? Es aditivo y no bloquea. La variante de filas × cantidad requiere antes `seat_id` determinísticos y layout persistido en Catalog (D3, follow-up).

# Ticketing Service (`ticketing_app`)

Microservicio núcleo del **Bounded Context de Inventario Vendible, Retenciones (*Holds*), Checkout, Emisión de Tickets y Devoluciones** de ByteTicket. Es el responsable de garantizar la invariante más crítica de la plataforma: **ningún asiento ni cupo de zona puede venderse dos veces**, incluso bajo contención extrema concurrente. Además, coordina la **Saga de checkout y devoluciones** con `payments`, aplica el **control de admisión** de `waiting-room` y acelera las consultas públicas de disponibilidad con **caché Look-Aside**.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8000` *(sin puerto publicado al host; solo accesible desde `gateway`)* |
| **Persistencia** | PostgreSQL 16 — esquema aislado `ticketing` (rol `ticketing_svc`, 8 migraciones Alembic) |
| **Caché de lectura** | Redis 7 dedicado (`redis-cache`, `allkeys-lru`) para `GET /events/{id}/availability` |
| **Mensajería** | RabbitMQ — **publica** en `ticketera.events` (Outbox) y **consume** `ticketing.catalog-events` + `ticketing.payments-events` |
| **Contrato OpenAPI** | [`docs/api/ticketing.openapi.yaml`](../../../docs/api/ticketing.openapi.yaml) |
| **ADRs relacionados** | [ADR 002](../../../docs/adr/002-Prevención%20de%20doble%20venta%20%28idempotencia%20y%20concurrencia%29.md) · [ADR 003](../../../docs/adr/003-Sala%20de%20espera%20virtual%20para%20eventos%20masivos.md) · [ADR 004](../../../docs/adr/004-Estrategia%20de%20caché%20multicapa.md) · [ADR 008](../../../docs/adr/008-Devoluciones.md) · [ADR 009](../../../docs/adr/009-Pagos,%20Saga%20y%20Outbox.md) · [ADR 010](../../../docs/adr/010-Autenticación%20y%20autorización.md) · [ADR 011](../../../docs/adr/011-Modelo%20de%20inventario%20numerado%20y%20no%20numerado.md) · [ADR 014](../../../docs/adr/014-Contrato%20de%20eventos%20de%20Catalog%20y%20su%20consumo.md) |
| **Specs OpenSpec** | [`ticketing-holds`](../../../openspec/specs/ticketing-holds/spec.md) · [`ticketing-orders-idempotency`](../../../openspec/specs/ticketing-orders-idempotency/spec.md) · [`ticketing-checkout-saga`](../../../openspec/specs/ticketing-checkout-saga/spec.md) · [`ticketing-catalog-sync`](../../../openspec/specs/ticketing-catalog-sync/spec.md) · [`ticketing-availability`](../../../openspec/specs/ticketing-availability/spec.md) · [`ticketing-admission-control`](../../../openspec/specs/ticketing-admission-control/spec.md) · [`ticketing-refunds`](../../../openspec/specs/ticketing-refunds/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Prevención estricta de doble venta (ADR 002 y ADR 011):**
  - **Asientos numerados (`NUMBERED`):** bloqueados por índice único parcial en `seat_allocation` sobre asientos activos (`HELD` / `SOLD`), garantizando que exactamente 1 de 100 solicitudes concurrentes sobre un asiento obtenga `201` y las otras 99 reciban `409 SEAT_UNAVAILABLE`.
  - **Zonas generales (`GENERAL`):** actualizadas atómicamente con lock transaccional preservando la invariante `capacity = available + held + sold` (`409 ZONE_SOLD_OUT` cuando el cupo llega a 0).
  - **Holds temporales (TTL 10 min):** capturan un *snapshot* del precio unitario y la moneda al momento de retener, y expiran automáticamente mediante un job de fondo (`expiration_service.py`) que libera el inventario.
- **Órdenes idempotentes + Circuit Breaker hacia Payments (ADR 009):**
  - `POST /orders` exige cabecera `Idempotency-Key` (UUID) y responde `202 ACCEPTED` en estado `PENDING_PAYMENT`, resolviendo el resultado final por eventos asíncronos.
  - La llamada síncrona inicial a `payments` está protegida por un **Circuit Breaker con ventana deslizante y bulkhead** (`payments_client`): cuando el circuito está abierto, responde `503 PAYMENTS_UNAVAILABLE` con `Retry-After` **sin crear la orden ni consumir la `Idempotency-Key`**.
- **Control de admisión de sala de espera (ADR 003 rev. 3):** si el evento proyectado tiene `requires_queue = true`, `POST /holds` exige la cabecera `X-Admission-Token` (JWT `ES256` emitido por `waiting-room`, verificado localmente contra su JWKS sin llamar al Waiting Room por request). Sin token válido responde `403 ADMISSION_REQUIRED`.
- **Devoluciones con aprobación administrativa y Saga (ADR 008 rev. 2):** el `client` solicita reembolso de una orden `PAID` (`REQUESTED`), un `admin` aprueba (`REFUND_IN_PROGRESS` + `payments.refund.requested.v1` vía Outbox) o rechaza (`REJECTED`), y al recibir `payments.refund.completed.v1` los tickets se anulan (`VOIDED`), el inventario vuelve a estar disponible y se registra auditoría en `refund_audit_log`.
- **Proyección local del catálogo + Caché Look-Aside (ADR 014 & ADR 004):** mantiene su propia proyección (`event_sale`, `inventory_section`, `seat`, `zone_inventory`) alimentada por eventos de Catalog y cachea `GET /events/{id}/availability` en `redis-cache` con degradación transparente a PostgreSQL.
- **Defensa en profundidad (ADR 010 rev. 3):** ignora cualquier header `X-User-*` y valida localmente el JWT `ES256` de Identity contra su JWKS (cacheado 10 min).

---

## 2. Arquitectura Interna y Contexto

```mermaid
flowchart LR
    GW["API Gateway (:8000)"] -->|"HTTP /holds · /orders<br/>/refunds · /availability"| API

    subgraph Ticketing["Ticketing Service (:8000 interno)"]
        API["Infrastructure / API<br/>routes: holds · orders · refunds<br/>availability · health · auth"]
        APP["Application<br/>HoldService · OrderService · RefundService<br/>AvailabilityService · ExpirationService<br/>CatalogEventsHandler · PaymentEventsHandler<br/>OutboxRelay · PaymentRetryService"]
        DOM["Domain<br/>Hold · Order · Ticket · Refund<br/>Allocation · Money · Errors"]
        PGAD["Postgres Adapters<br/>Repositories · Outbox · Inbox · UoW"]
        PAYCL["PaymentsHttpClient<br/>+ Circuit Breaker"]
        CAC["Cache Adapter<br/>RedisCache / NullCache"]
        MSG["RabbitMQ Adapters<br/>Publisher · 2 Quorum Consumers"]

        API --> APP
        APP --> DOM
        APP --> PGAD
        APP --> PAYCL
        APP --> CAC
        APP --> MSG
    end

    PGAD --> PG[("PostgreSQL 16<br/>esquema: ticketing<br/>rol: ticketing_svc")]
    CAC --> RC[("redis-cache<br/>disponibilidad")]
    PAYCL -->|"HTTP POST /payments<br/>timeout 6 s"| PAY["Payments (:8000)"]
    MSG <-->|"ticketera.events"| RMQ(("RabbitMQ"))
    API -.->|"JWKS auth"| ID["Identity (:8001)"]
    API -.->|"JWKS admisión"| WR["Waiting Room (:8004)"]

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef redis fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed
    classDef sec fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef pay fill:#831843,stroke:#f472b6,color:#fdf2f8

    class GW,API edge
    class APP app
    class DOM dom
    class PGAD,PAYCL,CAC,MSG adp
    class PG db
    class RC redis
    class RMQ mq
    class ID,WR sec
    class PAY pay
    style Ticketing fill:transparent,stroke:#6366f1,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Checkout completo: admisión, retención (*hold*) y Saga de pago

```mermaid
sequenceDiagram
    actor C as Cliente (JWT client)
    participant TCK as Ticketing (:8000)
    participant PG as PostgreSQL (ticketing)
    participant PAY as Payments (:8000)
    participant RMQ as RabbitMQ (ticketera.events)

    rect rgba(59, 130, 246, 0.12)
    C->>TCK: POST /holds (event_id, items) + X-Admission-Token (si requires_queue)
    TCK->>TCK: Valida JWT Identity + JWKS Waiting Room (si aplica)
    TCK->>PG: TX atómica: bloquea asientos/zona + crea hold (TTL 10 min)
    PG-->>TCK: OK (o 409 SEAT_UNAVAILABLE / ZONE_SOLD_OUT)
    TCK-->>C: 201 Created {hold_id, expires_at, total_minor}
    end

    rect rgba(245, 158, 11, 0.12)
    C->>TCK: POST /orders {hold_id} + Idempotency-Key (UUID)
    TCK->>TCK: Evalúa Circuit Breaker de Payments
    TCK->>PG: TX: verifica Idempotency-Key + crea orden PENDING_PAYMENT
    TCK->>PAY: POST /payments (Idempotency-Key = order_id)
    PAY-->>TCK: 201 / 202 (PENDING / SUCCEEDED / UNKNOWN)
    TCK-->>C: 202 Accepted {order_id, status: PENDING_PAYMENT}
    end

    rect rgba(16, 185, 129, 0.12)
    Note over PAY,RMQ: Resolución asíncrona (inmediata, webhook o resolver UNKNOWN)
    PAY->>RMQ: payments.payment.succeeded.v1 (o failed.v1)
    RMQ->>TCK: Consume ticketing.payments-events (inbox idempotente)
    alt Pago exitoso a tiempo
        TCK->>PG: Orden PAID + emite tickets + marca inventario SOLD + outbox ticketing.order.paid.v1
    else Pago fallido o hold vencido
        TCK->>PG: Orden FAILED + libera inventario + outbox ticketing.order.failed.v1
        Note over TCK: Si el pago llegó tarde y no se pudo readquirir, emite payments.refund.requested.v1
    end
    end
```

### 3.2. Flujo de Devoluciones con aprobación administrativa (ADR 008 rev. 2)

```mermaid
stateDiagram-v2
    [*] --> REQUESTED: POST /refunds (client, orden PAID, Idempotency-Key)
    REQUESTED --> REJECTED: POST /refunds/{id}/reject (admin, motivo obligatorio)
    REQUESTED --> REFUND_IN_PROGRESS: POST /refunds/{id}/approve (admin -> outbox payments.refund.requested.v1)
    REFUND_IN_PROGRESS --> COMPLETED: payments.refund.completed.v1 (orden REFUNDED, tickets VOIDED, libera inventario)
    REFUND_IN_PROGRESS --> FAILED: payments.refund.failed.v1 (orden queda PAID, tickets siguen válidos)
    REJECTED --> REQUESTED: Cliente puede volver a solicitar
    FAILED --> REQUESTED: Cliente puede volver a solicitar
    COMPLETED --> [*]

    classDef req fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef prog fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef ok fill:#065f46,stroke:#34d399,color:#ecfdf5
    classDef err fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    class REQUESTED req
    class REFUND_IN_PROGRESS prog
    class COMPLETED ok
    class REJECTED,FAILED err
```

---

## 4. API HTTP y Control de Acceso

Contrato formal completo en [`docs/api/ticketing.openapi.yaml`](../../../docs/api/ticketing.openapi.yaml).

| Método y Ruta | Rol requerido | Cabeceras clave | Descripción |
| :--- | :---: | :--- | :--- |
| `GET /events/{event_id}/availability` | Pública | — (`X-Cache` en resp.) | Disponibilidad en tiempo real (cacheada en `redis-cache`) de asientos y cupo de zonas |
| `POST /holds` | `client` | `Authorization`, `X-Admission-Token` *(si `requires_queue`)* | Retiene asientos o cantidad de zona por 10 min; captura snapshot de precios |
| `DELETE /holds/{hold_id}` | `client` (dueño) | `Authorization` | Libera manualmente un hold activo y devuelve el stock |
| `POST /orders` | `client` | `Authorization`, `Idempotency-Key` (oblig.) | Crea una orden idempotente (`202 PENDING_PAYMENT`) e inicia el cobro en Payments |
| `GET /orders` | `client` | `Authorization` | Historial paginado de órdenes del cliente autenticado |
| `GET /orders/{order_id}` | `client` (dueño) | `Authorization` | Detalle de orden, estado, tickets emitidos o motivo de fallo |
| `POST /refunds` | `client` | `Authorization`, `Idempotency-Key` (oblig.) | Solicita devolución de una orden `PAID` propia |
| `GET /refunds` | `client` / `admin` | `Authorization` | Lista devoluciones paginadas (`status` opcional; `client` ve propias, `admin` todas) |
| `GET /refunds/{refund_id}` | Dueño / `admin` | `Authorization` | Detalle y estado de una solicitud de devolución |
| `POST /refunds/{refund_id}/approve` | `admin` | `Authorization` | Aprueba la devolución, audita y publica `payments.refund.requested.v1` |
| `POST /refunds/{refund_id}/reject` | `admin` | `Authorization` | Rechaza la devolución con motivo obligatorio manteniendo tickets válidos |
| `GET /health` / `GET /metrics` | Interna | — | Salud del servicio y métricas Prometheus |

---

## 5. Modelo de Datos y Eventos (RabbitMQ)

### 5.1. Tablas del esquema `ticketing` (migraciones `0001` a `0008`)

- **Proyección de catálogo:** `event_sale` (`status`, `requires_queue`), `inventory_section`, `seat`, `zone_inventory` (`capacity`, `available`, `held`, `sold`).
- **Reserva y compra:** `hold`, `seat_allocation`, `zone_hold`, `idempotency_key`, `orders`, `ticket`.
- **Devoluciones y auditoría:** `refund` (`REQUESTED`, `REFUND_IN_PROGRESS`, `COMPLETED`, `REJECTED`, `FAILED`), `refund_audit_log`.
- **Mensajería transaccional:** `outbox` (relay a RabbitMQ) e `inbox` (deduplicación idempotente por `message_id` y consumidor).

### 5.2. Eventos publicados y consumidos (`ticketera.events`)

| Evento / Binding | Dirección | Cola / Productor | Propósito |
| :--- | :---: | :--- | :--- |
| `catalog.event.#`, `catalog.section.#` | **Consume** | `ticketing.catalog-events` (quorum + 4 wait + DLQ) | Proyecta eventos, secciones, asientos, zonas, cancelaciones y `requires_queue` (capa anticorrupción `catalog_contract.py`) |
| `payments.payment.#`, `payments.refund.completed.v1`, `payments.refund.failed.v1` | **Consume** | `ticketing.payments-events` (quorum + 4 wait + DLQ) | Resuelve órdenes `PENDING_PAYMENT` y cierra devoluciones `REFUND_IN_PROGRESS` |
| `ticketing.order.paid.v1` | **Publica** | Outbox Relay (`ticketing`) | Notifica compra confirmada (consumido por `recommendation` y `waiting-room` para liberar cupo activo) |
| `ticketing.order.failed.v1` | **Publica** | Outbox Relay (`ticketing`) | Notifica fallo/expiración de orden (consumido por `waiting-room` para liberar cupo activo) |
| `payments.refund.requested.v1` | **Publica** | Outbox Relay (`ticketing`) | Solicita ejecución de reembolso en `payments` (aprobación admin o compensación por pago tardío) |

---

## 6. Integraciones y Relaciones con el Ecosistema

| Relación | Servicio | Protocolo | Propósito |
| :--- | :--- | :---: | :--- |
| **Consumido por** | `gateway` | HTTP | Todo el tráfico de holds, órdenes, disponibilidad y devoluciones |
| **Llama síncronamente a** | `payments` | HTTP (`POST /payments`, timeout `6 s`) | Inicio del cobro protegido por Circuit Breaker + Bulkhead |
| **Valida JWKS contra** | `identity` y `waiting-room` | HTTP (`/.well-known/jwks.json`) | Verificación local de identidad (`ES256`) y tokens de admisión (`X-Admission-Token`) |
| **Consume eventos de** | `catalog` y `payments` | RabbitMQ (`ticketera.events`) | Sincronización de inventario vendible y resolución de pagos/reembolsos |
| **Produce eventos para** | `payments`, `recommendation`, `waiting-room` | RabbitMQ (`ticketera.events`) | Solicitudes de reembolso, registro de compras y liberación de cupo de cola |
| **Depende de** | `postgres`, `redis-cache`, `rabbitmq` | TCP | Persistencia transaccional, caché de disponibilidad (degradable) y mensajería |

---

## 7. Configuración, Observabilidad y Comandos Docker

### Variables principales (Circuit Breaker, caché y workers)

| Variable | Por defecto | Efecto |
| :--- | :-: | :--- |
| `TICKETING_BACKGROUND_ENABLED` | `true` (Compose) | Activa Outbox relay (`1 s`), reintento de inicio de pago (`1 s`), expiración de holds (`30 s`) y consumidores RabbitMQ |
| `PAYMENTS_BASE_URL` / `PAYMENTS_CALL_TIMEOUT_S` / `PAYMENTS_MAX_CONNECTIONS` | `http://payments:8000` / `6` / `50` | Destino, timeout y bulkhead hacia Payments |
| `BREAKER_FAILURE_RATE` / `_WINDOW_SIZE` / `_MIN_CALLS` / `_OPEN_SECONDS` | `0.5` / `20` / `10` / `30` | Parámetros del Circuit Breaker hacia Payments (`HALF_OPEN_PERMITS=3`) |
| `WR_JWKS_URL` | `http://waiting-room:8004/.well-known/jwks.json` | Clave pública para verificar `X-Admission-Token` |
| `CACHE_ENABLED` / `CACHE_REDIS_URL` | `true` / `redis://redis-cache:6379/0` | Caché Look-Aside de disponibilidad |
| `DB_POOL_SIZE` | `20` | Tamaño del pool de conexiones asyncpg |

### Comandos útiles (Docker-Only)

```bash
# Tests unitarios, concurrencia, saga, devoluciones y criterios de ADR
docker compose run --rm ticketing pytest tests -v
docker compose run --rm ticketing pytest tests -m adr_criteria

# Flujos E2E en vivo (checkout completo y devoluciones)
bash scripts/e2e_checkout.sh
bash scripts/e2e_refund.sh

# Linter
docker compose run --rm ticketing ruff check .
```

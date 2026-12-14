# Payments Service (`payments_app`)

Microservicio responsable del **Bounded Context de Procesamiento de Pagos y Reembolsos** de ByteTicket. Aísla la integración con la pasarela de pagos detrás de un puerto hexagonal (`PaymentGatewayPort`) implementado con una **pasarela mock determinística y configurable**, garantizando idempotencia, consistencia eventual con **Outbox/Inbox sobre RabbitMQ**, seguridad de webhooks firmados con **HMAC-SHA256** y cumplimiento estricto de **no persistir ni loguear datos de tarjeta (PAN/CVV)**.

| Atributo | Valor |
| :--- | :--- |
| **Puerto interno (Docker)** | `8000` *(estrictamente interno: **NO expuesto** en el API Gateway; solo lo invoca `ticketing`)* |
| **Persistencia** | PostgreSQL 16 — esquema aislado `payments` (rol `payments_svc`, 4 migraciones Alembic) |
| **Mensajería** | RabbitMQ — **publica** en `ticketera.events` (Outbox) y **consume** `payments.refund-requests` |
| **Contrato OpenAPI** | [`docs/api/payments.openapi.yaml`](../../../docs/api/payments.openapi.yaml) |
| **ADRs relacionados** | [ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md) · [ADR 008](../../../docs/adr/008-Devoluciones.md) · [ADR 009](../../../docs/adr/009-Pagos,%20Saga%20y%20Outbox.md) · [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) |
| **Specs OpenSpec** | [`payments-gateway`](../../../openspec/specs/payments-gateway/spec.md) · [`ticketing-checkout-saga`](../../../openspec/specs/ticketing-checkout-saga/spec.md) |

---

## 1. ¿Qué hace este servicio?

- **Aislamiento total de red y PCI-lite:** no está registrado en `ROUTE_TABLE` del API Gateway (cualquier acceso externo recibe `404`). Además, `POST /payments` rechaza con `422 VALIDATION_ERROR` cualquier campo extra como `card_number` o `cvv`: nunca existen datos de tarjeta en memoria, tablas ni logs.
- **Idempotencia por `Idempotency-Key` (UUID):** reintentar un cobro con la misma clave y mismo payload devuelve `200 OK` con el resultado existente sin cobrar dos veces; reutilizar la clave con un payload distinto devuelve `422 IDEMPOTENCY_KEY_REUSED`.
- **Manejo de incertidumbre real (timeouts y confirmaciones tardías):**
  - Si la pasarela responde lento y supera `GATEWAY_TIMEOUT_S`, el pago queda `UNKNOWN` (`202 Accepted`) **sin emitir eventos todavía**, y un job de fondo (`unknown_resolver.py`) consulta a la pasarela hasta resolverlo definitivamente a `SUCCEEDED` o `FAILED`.
  - Si la pasarela confirma asíncronamente (`late_confirmation`), entrega un webhook en `POST /webhooks/gateway` firmado con `HMAC-SHA256` y ventana temporal `±5 min`, deduplicado en `webhook_event`.
- **Reembolsos resilientes en 3 pasos (fuera de transacción SQL):**
  1. Transacción corta 1: registra `inbox` + crea `refund` en estado `PENDING`.
  2. Llamada a la pasarela **fuera de transacción**, idempotente por `refund_id`.
  3. Transacción corta 2: actualiza `refund` a `COMPLETED` o `FAILED` y escribe el evento en `payments.outbox`.
  Si el proceso cae entre los pasos o la pasarela falla temporalmente, el worker de recuperación retoma los reembolsos `PENDING` con **backoff exponencial** (`30 s`, `60 s`, `120 s`… hasta `300 s`), garantizando a lo sumo un reembolso activo por pago.

---

## 2. Arquitectura Interna y Contexto

```mermaid
flowchart LR
    TCK["Ticketing (:8000)"] -->|"HTTP interno POST /payments<br/>+ Idempotency-Key"| API
    MOCKGW["Pasarela Mock / Externa"] -->|"POST /webhooks/gateway<br/>HMAC-SHA256 + X-Timestamp"| API

    subgraph Payments["Payments Service (:8000 interno)"]
        API["Infrastructure / API<br/>routes: payments · webhooks · health"]
        APP["Application<br/>PaymentService · WebhookService<br/>RefundService · UnknownResolver<br/>OutboxRelay · EventConsumer"]
        DOM["Domain<br/>Payment · Refund · Money · Errors"]
        GWAD["PaymentGatewayPort<br/>MockPaymentGateway<br/>(success · reject · timeout · late)"]
        PGAD["Postgres Adapters<br/>Repositories · Outbox · UoW"]
        MSG["RabbitMQ Adapters<br/>Publisher · Quorum Consumer"]

        API --> APP
        APP --> DOM
        APP --> GWAD
        APP --> PGAD
        APP --> MSG
    end

    PGAD --> PG[("PostgreSQL 16<br/>esquema: payments<br/>rol: payments_svc")]
    MSG <-->|"ticketera.events"| RMQ(("RabbitMQ"))
    RMQ -.->|"payment.* / refund.*"| TCK

    classDef edge fill:#1e3a8a,stroke:#60a5fa,color:#ffffff
    classDef app fill:#134e4a,stroke:#2dd4bf,color:#f0fdfa
    classDef dom fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef adp fill:#1e293b,stroke:#94a3b8,color:#f1f5f9
    classDef db fill:#0c4a6e,stroke:#38bdf8,color:#f0f9ff
    classDef mq fill:#7c2d12,stroke:#fb923c,color:#fff7ed
    classDef ext fill:#831843,stroke:#f472b6,color:#fdf2f8

    class TCK,API edge
    class APP app
    class DOM dom
    class GWAD,PGAD,MSG adp
    class PG db
    class RMQ mq
    class MOCKGW ext
    style Payments fill:transparent,stroke:#ec4899,stroke-width:2px
```

---

## 3. Flujos Principales de Funcionamiento

### 3.1. Ciclo de vida de un Pago (4 modos de la pasarela mock)

```mermaid
stateDiagram-v2
    [*] --> SUCCEEDED: Modo success (201) -> outbox payment.succeeded.v1
    [*] --> FAILED: Modo reject (201) -> outbox payment.failed.v1
    [*] --> PENDING: Modo late_confirmation (201)
    [*] --> UNKNOWN: Modo timeout supera GATEWAY_TIMEOUT_S (202, sin evento)

    PENDING --> SUCCEEDED: POST /webhooks/gateway firmado (HMAC-SHA256)
    PENDING --> FAILED: POST /webhooks/gateway (payment.failed)

    UNKNOWN --> SUCCEEDED: UnknownResolver consulta pasarela -> outbox payment.succeeded.v1
    UNKNOWN --> FAILED: UnknownResolver consulta pasarela -> outbox payment.failed.v1

    SUCCEEDED --> [*]
    FAILED --> [*]

    classDef ok fill:#065f46,stroke:#34d399,color:#ecfdf5
    classDef err fill:#7f1d1d,stroke:#f87171,color:#fef2f2
    classDef warn fill:#78350f,stroke:#fbbf24,color:#fffbeb
    classDef unk fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    class SUCCEEDED ok
    class FAILED err
    class PENDING warn
    class UNKNOWN unk
```

### 3.2. Saga de Reembolso en 3 pasos (resiliente ante caídas)

```mermaid
sequenceDiagram
    participant RMQ as RabbitMQ (payments.refund-requests)
    participant PAY as Payments (:8000)
    participant PG as PostgreSQL (payments)
    participant GW as PaymentGatewayPort

    rect rgba(59, 130, 246, 0.12)
    RMQ->>PAY: payments.refund.requested.v1 {payment_id, refund_id}
    PAY->>PG: TX corta 1: INSERT inbox + INSERT refund (PENDING)
    end

    rect rgba(245, 158, 11, 0.12)
    Note over PAY,GW: Llamada externa FUERA de transacción SQL (idempotente por refund_id)
    PAY->>GW: refund(payment_ref, refund_id)
    end

    alt Respuesta definitiva de pasarela
        rect rgba(16, 185, 129, 0.12)
        GW-->>PAY: COMPLETED o REJECTED
        PAY->>PG: TX corta 2: UPDATE refund + INSERT outbox (refund.completed.v1 / failed.v1)
        PAY->>RMQ: Outbox Relay publica resultado hacia Ticketing
        end
    else Caída de servicio o error transitorio
        Note over PAY,PG: El refund queda PENDING; el resolver lo retoma con backoff (30s..300s) usando el mismo refund_id
    end
```

---

## 4. API HTTP (Solo red interna)

Contrato formal completo en [`docs/api/payments.openapi.yaml`](../../../docs/api/payments.openapi.yaml).

| Ruta | Éxito | Errores |
| :--- | :--- | :--- |
| `POST /payments` (`Idempotency-Key`: UUID; `{order_id, amount_minor, currency}`) | `201` (`SUCCEEDED`, `FAILED` o `PENDING`), `202` (`UNKNOWN`), `200` (repetición idempotente) | `422 IDEMPOTENCY_KEY_REQUIRED`, `422 IDEMPOTENCY_KEY_REUSED`, `422 VALIDATION_ERROR` |
| `GET /payments/{payment_id}` | `200` | `404 PAYMENT_NOT_FOUND` |
| `POST /webhooks/gateway` (`X-Signature`, `X-Timestamp`) | `200` (`processed`, `duplicate` o `ignored`) | `401 INVALID_SIGNATURE` |
| `GET /health` / `GET /metrics` | `200` | — |

### Seguridad de Webhooks (`POST /webhooks/gateway`)
- Cuerpo: `{"event_id": "...", "type": "payment.succeeded" | "payment.failed", "payment_ref": "<Idempotency-Key>"}`.
- `X-Timestamp`: ISO 8601 con zona horaria dentro de `±5 min` del reloj del servicio.
- `X-Signature`: `HMAC-SHA256` hexadecimal de `"<X-Timestamp>.<cuerpo exacto>"` con `GATEWAY_WEBHOOK_SECRET`.
- Firma inválida o fuera de ventana responde `401` sin efecto; un `event_id` repetido responde `200 duplicate`.

---

## 5. Modelo de Datos y Eventos (RabbitMQ)

### 5.1. Tablas del esquema `payments` (migraciones `0001` a `0004`)
- `payment`: pagos registrados con clave de idempotencia, estado (`PENDING`, `UNKNOWN`, `SUCCEEDED`, `FAILED`) y referencia de pasarela.
- `refund`: solicitudes de reembolso con estado (`PENDING`, `COMPLETED`, `FAILED`), contador de intentos/backoff y unicidad de a lo sumo un reembolso activo por pago.
- `webhook_event`: registro de `event_id` procesados para idempotencia de webhooks.
- `outbox` e `inbox`: patrón transaccional Outbox/Inbox para entrega garantizada y consumo idempotente.

### 5.2. Contrato de eventos en `ticketera.events`

| Evento | Dirección | Cola / Destino | `payload` |
| :--- | :---: | :--- | :--- |
| `payments.payment.succeeded.v1` | **Publica** | Outbox → `ticketera.events` | `payment_id`, `order_id`, `amount_minor`, `currency`, `gateway_ref` |
| `payments.payment.failed.v1` | **Publica** | Outbox → `ticketera.events` | `payment_id`, `order_id`, `amount_minor`, `currency`, `reason` |
| `payments.refund.requested.v1` | **Consume** | `payments.refund-requests` (quorum + 4 wait + DLQ) | `payment_id`, `refund_id` |
| `payments.refund.completed.v1` | **Publica** | Outbox → `ticketera.events` | `payment_id`, `refund_id` |
| `payments.refund.failed.v1` | **Publica** | Outbox → `ticketera.events` | `payment_id`, `refund_id`, `reason` (`PAYMENT_NOT_FOUND`, `PAYMENT_NOT_SUCCEEDED`, `REFUND_ALREADY_REQUESTED`, `GATEWAY_REJECTED`) |

---

## 6. Configuración, Simulación de Escenarios y Comandos Docker

### Variables del mock y workers

| Variable | Valores | Por defecto | Efecto |
| :--- | :--- | :-: | :--- |
| `MOCK_GATEWAY_BEHAVIOR` | `success`, `reject`, `timeout`, `late_confirmation` | `success` | Comportamiento simulado de la pasarela |
| `MOCK_TIMEOUT_RESOLVES_TO` | `succeeded`, `failed` | `succeeded` | En `timeout`, resultado real al consultar la pasarela |
| `GATEWAY_TIMEOUT_S` | segundos | `5` | Plazo antes de dejar el pago en `UNKNOWN` |
| `MOCK_LATE_DELAY_S` | segundos | `2` | En `late_confirmation`, demora hasta disparar el webhook firmado |
| `GATEWAY_WEBHOOK_SECRET` | texto | `dev-webhook-secret` | Secreto HMAC-SHA256 compartido con la pasarela |
| `PAYMENTS_BACKGROUND_ENABLED` | `true`/`false` | `true` (Compose) | Activa Outbox relay, `UnknownResolver` (`10 s`), consumidor y reintento de reembolsos (`10 s`) |
| `REFUND_RESUME_AFTER_S` / `REFUND_RETRY_CAP_S` | segundos | `30` / `300` | Ventana de gracia y techo de backoff exponencial para reembolsos `PENDING` |

### Cómo simular cada modo en vivo

```bash
# 1) reject: pago rechazado -> 201 FAILED + payments.payment.failed.v1
MOCK_GATEWAY_BEHAVIOR=reject docker compose up -d payments

# 2) late_confirmation: 201 PENDING -> a los 2 s webhook firmado -> SUCCEEDED
MOCK_GATEWAY_BEHAVIOR=late_confirmation MOCK_LATE_DELAY_S=2 docker compose up -d payments

# 3) timeout resuelto automáticamente por UnknownResolver
MOCK_GATEWAY_BEHAVIOR=timeout GATEWAY_TIMEOUT_S=1 MOCK_TIMEOUT_RESOLVES_TO=succeeded UNKNOWN_RESOLVER_INTERVAL_S=3 \
  docker compose up -d payments

# Volver a configuración por defecto
docker compose up -d payments
```

### Tests y linter (Docker-Only)

```bash
docker compose run --rm payments pytest tests -v
docker compose run --rm payments ruff check .
```

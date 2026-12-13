# Design — `11-refunds-saga`

## Context

Rama `E3-feature/11-refunds-saga`. Implementa el [ADR 008 (rev. 2 — Devoluciones)](../../../docs/adr/008-Devoluciones.md) sobre la arquitectura de `Ticketing` (`03-ticketing-checkout`, `06-catalog-ticketing-relay`, `07-cache-multicapa`), `Payments` y `API Gateway`.

**Coordinación obligatoria con `12-virtual-waiting-room` (Julián):**
- La rama `origin/E3-feature/12-virtual-waiting-room` introduce la migración `0007_event_sale_requires_queue.py` en `Ticketing` y modifica `event_sale`, `route_table.py`, `ticketing.openapi.yaml`, `fakes_ticketing.py`, `support_ticketing.py` y `test_app_ports.py`.
- **Acuerdo de equipo:** `12-virtual-waiting-room` se mergea primero a `Development`; luego `E3-feature/11-refunds-saga` incorpora `Development` y crea su migración como **`0008_refunds_workflow_and_audit.py`** (`down_revision = "0007"`), evitando doble *head* en Alembic.

**Reutilización de `Payments` (`payments_app/application/refund_service.py`):**
- `Payments` ya consume `payments.refund.requested.v1`, aplica idempotencia por `refund_id`, ejecuta la pasarela mock con reintentos exponenciales (`resume_pending` mientras la pasarela está caída) y publica `payments.refund.completed.v1` o `payments.refund.failed.v1`.
- Su índice único parcial permite **un único refund activo (`status != 'FAILED'`) por `payment_id`**, por lo que tras un `FAILED` definitivo acepta un nuevo `refund_id` para el mismo pago.

## Decisiones de Diseño (ADR 008 rev. 2)

1. **Alcance por orden completa (1:1 con `payment_id`):** cada solicitud de devolución devuelve la orden completa y todos sus tickets, alineándose 1:1 con `Payments`. Reembolsos parciales de un subconjunto de asientos quedan documentados como extensión futura.
2. **Identificador por intento (`uuid4`) + índice único parcial:** se reemplaza `uuid5(order_id)` por `uuid4()` junto al índice único parcial `uq_refund_active_order ON refund (order_id) WHERE status IN ('REQUESTED', 'REFUND_IN_PROGRESS')`. Esto garantiza un único refund activo bajo concurrencia y permite:
   - Que un cliente vuelva a solicitar tras un `REJECTED`.
   - Que un admin/cliente reintente tras un `FAILED` definitivo.
   - Que la cancelación de evento no colisione silenciosamente con un refund previo.
3. **Semántica unívoca de estados de `Refund`:**
   - `REQUESTED`: solicitud del cliente pendiente de revisión administrativa (no enviada a `Payments`).
   - `REFUND_IN_PROGRESS`: aprobada por `admin` o generada automáticamente (`LATE_PAYMENT` / `EVENT_CANCELLED`) y encolada en `ticketing.outbox`.
   - `COMPLETED`: confirmada por `payments.refund.completed.v1` (estado final).
   - `REJECTED`: rechazada por `admin` (estado final; tickets siguen `ISSUED`).
   - `FAILED`: fallo definitivo reportado por `payments.refund.failed.v1` (estado final; tickets vuelven a `ISSUED`, inventario permanece `SOLD`, se audita y se emite log `ERROR` de alerta para reintento manual).
   - **Nota sobre pasarela caída:** `Payments` nunca emite `FAILED` por caída/timeout de pasarela (mantiene `PENDING` con backoff); por ende en `Ticketing` el refund sigue `REFUND_IN_PROGRESS` sin liberar inventario hasta confirmación.
4. **Control optimista (`version` / `StaleVersion`) e `Idempotency-Key`:**
   - `POST /refunds` reutiliza el puerto `IdempotencyRequest` y la tabla `ticketing.idempotency_key` (migración `0003`) para respuestas idempotentes exactas.
   - `refund.version` resuelve carreras entre `approve`, `reject` y `catalog.event.cancelled.v1`.
5. **Proyección de `starts_at` sin consultar `Catalog`:** `catalog_contract.py` parsea `starts_at` en `PublishedEvent` y `UpdatedEvent`; `event_sale.starts_at` se actualiza en ambos handlers de `CatalogEventsHandler` para evaluar la ventana de 48 h (`REFUND_MIN_HOURS_BEFORE_EVENT`) incluso si un evento fue reprogramado.
6. **Convención `Clock` (sin `DEFAULT now()`):** todos los timestamps (`refund.created_at`, `decided_at`, `refund_audit_log.created_at`) provienen del puerto `Clock`, consistente con las migraciones `0002` y `0005`.
7. **Liberación íntegra de inventario (`capacity = available + held + sold`):** al llegar `payments.refund.completed.v1` para `kind in (CUSTOMER_REQUEST, EVENT_CANCELLED)`, en una única transacción:
   - `refund.status = 'COMPLETED'`
   - `orders.status = 'REFUNDED'` (nueva transición `PAID → REFUNDED` en `Order`)
   - `ticket.status = 'REFUNDED'`
   - `seat_allocation.status = 'RELEASED'` (donde `hold_id = order.hold_id AND status = 'SOLD'`)
   - `zone_hold.status = 'RELEASED'` (donde `hold_id = order.hold_id AND status = 'SOLD'`)
   - `hold.status = 'RELEASED'` (nuevo método de dominio `Hold.release_after_refund()`)
   - `zone_inventory.available = available + qty` por cada zona del hold
   - Outbox `ticketing.order.refunded.v1` (payload: `refund_id`, `order_id`, `user_id`, `event_id`, `payment_id`, `kind`)
   - `uow.after_commit(...)` invalida caché de disponibilidad con `AvailabilityCacheInvalidator`.
   - Para `kind == LATE_PAYMENT`, el inventario ya estaba liberado y no se toca.
8. **Cancelación de evento por lotes y pagos tardíos sobre evento cancelado:**
   - `CatalogEventsHandler._on_cancelled` recorre las órdenes `PAID` del evento en lotes acotados (`REFUND_CANCEL_BATCH_SIZE`, default `100`, cursor por `order_id`): si la orden ya tiene un refund `REQUESTED`, lo promueve a `REFUND_IN_PROGRESS` (auditado `AUTO_CANCELLED`); si no tiene refund activo, crea uno `EVENT_CANCELLED` en `REFUND_IN_PROGRESS`. En ambos casos marca tickets `REFUND_IN_PROGRESS` y encola `payments.refund.requested.v1`.
   - En `PaymentEventsHandler._on_payment_succeeded`, si el evento de la orden `PENDING_PAYMENT` ya figura `CANCELLED` en `event_sale`, la orden pasa a `FAILED_LATE_PAYMENT` (o se libera el hold si aún estaba `HELD`) y se dispara reembolso automático `EVENT_CANCELLED` en `REFUND_IN_PROGRESS`.
9. **Observabilidad (ADR 013):** métrica Prometheus `ticketing_refunds_total{status,kind}` + logs estructurados con `refund_id`, `order_id`, `event_id` y `trace_id`.

## Modelo de Datos (Migración `0008_refunds_workflow_and_audit.py`)

| Tabla | Cambios | Notas |
| :--- | :--- | :--- |
| `ticketing.event_sale` | `+ starts_at TIMESTAMPTZ NULL` | Poblada por `catalog.event.{published,updated}.v1` |
| `ticketing.orders` | Actualizar `CHECK` de `status`: agregar `'REFUNDED'` | Conserva filas existentes intactas |
| `ticketing.ticket` | Actualizar `CHECK` de `status`: `'ISSUED'`, `'CANCELLED'`, `'REFUND_IN_PROGRESS'`, `'REFUNDED'` | Permite invalidar durante refund y revertir a `ISSUED` si `FAILED` |
| `ticketing.refund` | `+ user_id UUID NULL`, `+ event_id UUID NULL`, `+ kind TEXT NOT NULL DEFAULT 'LATE_PAYMENT'`, `+ version INTEGER NOT NULL DEFAULT 1`, `+ decided_by UUID NULL`, `+ decided_at TIMESTAMPTZ NULL`, `+ decision_note TEXT NULL`; migrar `status='REQUESTED'` previos a `'REFUND_IN_PROGRESS'`; ampliar `CHECK` a `('REQUESTED','REFUND_IN_PROGRESS','COMPLETED','REJECTED','FAILED')`; `CREATE UNIQUE INDEX uq_refund_active_order ON refund (order_id) WHERE status IN ('REQUESTED','REFUND_IN_PROGRESS')` | Reutiliza `created_at` existente (sin `DEFAULT now()`) |
| `ticketing.refund_audit_log` | Nueva tabla append-only: `audit_id UUID PK`, `refund_id UUID NOT NULL REFERENCES refund(refund_id)`, `order_id UUID NOT NULL`, `actor_id UUID NULL`, `actor_role TEXT NOT NULL`, `action TEXT NOT NULL`, `note TEXT NULL`, `created_at TIMESTAMPTZ NOT NULL` + índice `(refund_id, created_at)` | `created_at` provisto por `Clock` |

## Flujo de Secuencia (Mermaid)

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant A as Admin (Bruno / E2E)
    participant G as API Gateway (:8000)
    participant T as Ticketing (schema: ticketing)
    participant R as RabbitMQ (ticketera.events)
    participant P as Payments (schema: payments)
    participant RC as Redis Cache

    C->>G: POST /refunds {order_id, reason} + Idempotency-Key
    G->>T: forward (JWT rol=client, Idempotency-Key)
    T->>T: TX: valida owner, PAID, ventana 48h, uq_refund_active_order -> refund(REQUESTED) + audit
    T-->>C: 201 Created (status=REQUESTED; tickets siguen ISSUED)

    A->>G: POST /refunds/{id}/approve {note}
    G->>T: forward (JWT rol=admin)
    T->>T: TX: refund(REFUND_IN_PROGRESS, v+1), tickets(REFUND_IN_PROGRESS), audit(APPROVED), outbox(payments.refund.requested.v1)
    T-->>A: 200 OK (status=REFUND_IN_PROGRESS)

    T->>R: payments.refund.requested.v1 (Outbox Relay)
    R->>P: RefundService.process() (idempotente por refund_id + backoff si pasarela caída)
    alt Pasarela confirma
        P->>R: payments.refund.completed.v1
        R->>T: PaymentEventsHandler._on_refund_completed()
        T->>T: TX: refund=COMPLETED, orders=REFUNDED, tickets=REFUNDED, hold/seats/zone_hold=RELEASED, zone.available+=qty, audit, outbox(ticketing.order.refunded.v1)
        T--)RC: AvailabilityCacheInvalidator.invalidate(event_id)
    else Error definitivo en Payments
        P->>R: payments.refund.failed.v1
        R->>T: PaymentEventsHandler._on_refund_failed()
        T->>T: TX: refund=FAILED, tickets=ISSUED, audit(FAILED) + log ERROR (inventario queda SOLD)
    end
```

## Integración en Gateway, ByteTicket Web y Demo Admin

- **Gateway (`route_table.py`):** 5 nuevas rutas hacia `ticketing`: `POST /refunds` (`CLIENT_ONLY`), `GET /refunds` y `GET /refunds/{refund_id}` (`CLIENT_OR_ADMIN`), `POST /refunds/{refund_id}/approve` y `/reject` (`ADMIN_ONLY`).
- **ByteTicket Web (`src/frontend/`):** en **Mis tickets** (`purchase.py` + `tickets.html`), botón **"Solicitar devolución"** para órdenes `PAID` (con `Idempotency-Key` en campo oculto) y badge con el estado del reembolso (`Solicitada`, `En proceso`, `Reembolsada`, `Rechazada`, `Fallida`).
- **Demo de flujo admin:** colección `bruno/03-refunds/` + script `scripts/e2e_refund.sh` (ejecuta cliente → `POST /refunds` → admin `POST /refunds/{id}/approve` → espera `COMPLETED` → verifica que el asiento vuelve a estar disponible y se puede volver a comprar).

## Risks / Trade-offs

- **Consumo de `ticketing.order.refunded.v1` en `recommendation`:** queda documentado como follow-up liviano para descontar compras reembolsadas del perfil del usuario sin acoplar este change a `recommendation`.
- **Eventos proyectados antes de `0008` con `starts_at IS NULL`:** si `event_sale.starts_at` es `NULL`, la validación de ventana de 48 h no bloquea erróneamente compras históricas.

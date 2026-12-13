# Proposal

## Why

La Etapa III requiere implementar el flujo completo de **devoluciones de entradas** ([ADR 008](../../../docs/adr/008-Devoluciones.md), [ADR 009](../../../docs/adr/009-Pagos,%20Saga%20y%20Outbox.md)): los clientes deben poder solicitar la devolución de una orden paga, los administradores deben poder aprobarla o rechazarla con motivo auditado, y el inventario (asientos numerados, `hold`, `zone_hold` y `zone_inventory`) debe liberarse **únicamente cuando `Payments` confirma el reembolso (`COMPLETED`)**, garantizando consistencia entre dinero, tickets e inventario ante fallos de pasarela o concurrencia. Además, la cancelación de un evento por el organizador o administrador debe disparar devoluciones automáticas idempotentes en lote para las órdenes pagas de ese evento.

## What Changes

- **ADR 008 (rev. 2 — Aceptado):** actualizar [docs/adr/008-Devoluciones.md](../../../docs/adr/008-Devoluciones.md) pasando a estado **Aceptado** y formalizando los ajustes frente al borrador inicial: reembolso a nivel de orden completa (alineado 1:1 con la unicidad `payment_id` de `Payments`), máquina de estados real (el reintento con backoff vive en `Payments`; en `Ticketing` el refund permanece en `REFUND_IN_PROGRESS` mientras la pasarela está caída), consulta de estado sin canal push de notificaciones, ausencia de check-in de ticket usado y conciliación diaria diferida.
- **Coordinación con `12-virtual-waiting-room`:** la migración de `Ticketing` se numera **`0008_refunds_workflow_and_audit.py`** (`down_revision = "0007"`), esperando que `12-virtual-waiting-room` (migración `0007_event_sale_requires_queue.py`) mergee primero a `Development` para evitar doble *head* en Alembic.
- **Evolución del dominio, esquema y API de devoluciones en `Ticketing`** (`src/backend/ticketing/`):
  - **Identidad y unicidad:** cada intento de reembolso genera su propio `refund_id = uuid4()` protegido por un índice único parcial de **un único refund activo por orden** (`WHERE status IN ('REQUESTED', 'REFUND_IN_PROGRESS')`), permitiendo volver a solicitar tras un `REJECTED` o reintentar tras un `FAILED`.
  - **Estados sin ambigüedad:**
    - `REQUESTED`: solicitud de cliente pendiente de decisión administrativa (aún no enviada a `Payments`).
    - `REFUND_IN_PROGRESS`: aprobado por `admin` o generado automáticamente (`LATE_PAYMENT` / `EVENT_CANCELLED`) y encolado en `ticketing.outbox` (`payments.refund.requested.v1`).
    - `COMPLETED`, `REJECTED`, `FAILED`: estados finales. Ante `FAILED` definitivo de `Payments`, los tickets vuelven de `REFUND_IN_PROGRESS` a `ISSUED`, se registra auditoría y alerta `ERROR`, y el inventario no se libera.
  - **Migración `0008_refunds_workflow_and_audit.py`** (respetando la convención sin `DEFAULT now()`, usando puerto `Clock`):
    - Agrega `starts_at` en `ticketing.event_sale` (parseado en `catalog_contract.py` y actualizado tanto en `published` como en `updated`).
    - Extiende `ticketing.refund` (`user_id`, `event_id`, `kind`, `version`, `decided_by`, `decided_at`, `decision_note`, migrando filas previas `REQUESTED` a `REFUND_IN_PROGRESS` + `kind='LATE_PAYMENT'`), reemplaza `CHECK` en `orders.status` (`+ REFUNDED`) y `ticket.status` (`+ REFUND_IN_PROGRESS`, `+ REFUNDED`), agrega índice único parcial de refund activo y crea la tabla append-only `ticketing.refund_audit_log`.
  - **Endpoints HTTP en `Ticketing`** (validación JWT + rol en defensa en profundidad, ADR 010):
    - `POST /refunds` (`client`, `Idempotency-Key` obligatoria vía tabla `idempotency_key`, body `{order_id, reason}`): valida propiedad, orden `PAID`, ausencia de refund activo y ventana configurable `REFUND_MIN_HOURS_BEFORE_EVENT` (default `48 h`).
    - `GET /refunds` (`client` propios / `admin` todos, paginado `page`/`page_size`, filtro `?status=`) y `GET /refunds/{refund_id}` (`client` dueño o `admin`; devuelve `404` ante acceso ajeno para no filtrar existencia).
    - `POST /refunds/{refund_id}/approve` (`admin`, `{note?}`) y `POST /refunds/{refund_id}/reject` (`admin`, `{reason}`), con control optimista `version` (`StaleVersion` → `409`) y registro en `refund_audit_log`.
  - **Cierre de Saga (`PaymentEventsHandler`):**
    - En `payments.refund.completed.v1` (solo si `refund.status == REFUND_IN_PROGRESS`): en una sola transacción marca `refund = COMPLETED`, `orders = REFUNDED`, `ticket = REFUNDED`, libera **completamente** el inventario (`seat_allocation`, `zone_hold` y `hold` pasan de `SOLD` a `RELEASED`, y `zone_inventory.available += qty`), emite `ticketing.order.refunded.v1` por Outbox e invalida la caché de disponibilidad (`AvailabilityCacheInvalidator`). Para `LATE_PAYMENT`, mantiene el comportamiento sin tocar inventario.
    - Si llega `payments.payment.succeeded.v1` para una orden cuyo evento ya está `CANCELLED`, dispara reembolso automático `EVENT_CANCELLED` en lugar de dejarla `PAID`.
  - **Cancelación de evento (`CatalogEventsHandler._on_cancelled`):** procesa por lotes acotados (`REFUND_CANCEL_BATCH_SIZE`) todas las órdenes `PAID` del evento: promueve a `REFUND_IN_PROGRESS` cualquier refund `REQUESTED` existente y crea refunds `EVENT_CANCELLED` para las demás, encolando `payments.refund.requested.v1` de forma idempotente.
  - **Observabilidad (ADR 013):** métrica Prometheus `ticketing_refunds_total{status,kind}` y logs estructurados con `refund_id`, `order_id` y `trace_id`.
- **Integración en API Gateway (`src/backend/gateway/`):** 5 rutas RBAC hacia `ticketing` (`POST /refunds`, `GET /refunds`, `GET /refunds/{refund_id}`, `POST /refunds/{refund_id}/approve`, `POST /refunds/{refund_id}/reject`).
- **Integración en ByteTicket Web (`src/frontend/`):** solicitud de devolución con `Idempotency-Key` y visualización de estado en **Mis tickets**.
- **Demo y contratos:** ampliación de `docs/api/ticketing.openapi.yaml`, actualización de `docs/api/README.md`, colección `bruno/03-refunds/` y script `scripts/e2e_refund.sh` (permitiendo demostrar también la aprobación `admin`, ya que la web no incluye panel admin).
- **Fuera de alcance explícito:** reembolsos parciales de un subconjunto de asientos de una misma orden, panel administrativo en la demo web, consumo de `ticketing.order.refunded.v1` en `recommendation` (follow-up) y conciliación bancaria diaria.

## Capabilities

### New Capabilities
- `ticketing-refunds`: flujo completo de devoluciones con solicitud idempotente del cliente, aprobación/rechazo administrativo auditado con control optimista, Saga con liberación íntegra de inventario (`hold`, `seat_allocation`, `zone_hold`, `zone_inventory`) solo al completar, recuperación ante `FAILED`, devoluciones automáticas en lote al cancelar un evento y observabilidad dedicada.

### Modified Capabilities
- `gateway-rbac`: incorporación de las 5 rutas RBAC de `/refunds` hacia `ticketing`.

## Impact

- **Bounded Contexts:** `Ticketing` (`src/backend/ticketing/`, migración `0008`), `API Gateway` (`route_table.py`), `ByteTicket Web` (`src/frontend/`). `Payments` reutiliza su `RefundService` existente sin cambios de esquema.
- **ADRs:** actualiza a **Aceptado (rev. 2)** el **ADR 008**, alineado con ADR 002, ADR 004, ADR 009, ADR 010, ADR 012, ADR 013 y ADR 014.
- **Contratos, Demo y CI:** `docs/api/ticketing.openapi.yaml`, `docs/api/README.md`, `bruno/03-refunds/`, `scripts/e2e_refund.sh`.
- **Rama:** `E3-feature/11-refunds-saga` (*Lane Code* — requiere Issue en GitHub y merge previo de `12-virtual-waiting-room` antes del PR a `Development`).

## ADR 008: Devoluciones

**Estado:** Aceptado (rev. 2 — alineado con `11-refunds-saga`) · **Fecha:** 13/12/2026 · **Etapa:** III

**Drivers:** el enunciado exige que los clientes soliciten devoluciones y que los administradores las aprueben o rechacen, liberando el asiento o la zona correspondiente; la operación involucra dinero, tickets e inventario en dos servicios y debe tolerar fallos de la pasarela.

**Contexto:** la Etapa I implementó la infraestructura de reembolsos automáticos en `Payments` (idempotencia por `refund_id`, reintentos con backoff exponencial e índice único parcial de 1 refund activo por `payment_id`) únicamente para pagos tardíos (`FAILED_LATE_PAYMENT`). En Etapa III se completa la Saga orquestada por `Ticketing` para devoluciones solicitadas por clientes con aprobación administrativa y devoluciones masivas por cancelación de eventos (ADR 009, ADR 014).

**Alternativas consideradas:**

- *Reembolso automático sin aprobación*: descartado como regla general (el enunciado exige aprobación administrativa), salvo en cancelación del evento y pago tardío.
- *Transacción distribuida (2PC) entre Ticketing y Payments*: descartada; las pasarelas no participan en 2PC.
- *Liberar el asiento al solicitar la devolución*: descartado; permitiría revender un ticket todavía válido. El inventario se libera únicamente cuando `Payments` confirma `COMPLETED`.
- *Reembolso parcial por asiento individual dentro de una orden multi-asiento*: descartado para esta etapa; requeriría romper la unicidad 1:1 `payment_id` en `Payments` y agregar montos parciales. Se adopta reembolso a nivel de **orden completa** (todos sus tickets, asientos y zonas) y se documenta el reembolso parcial como extensión futura.

**Decisión:**

1. **Alcance y unicidad (`refund_id` por intento + índice único parcial):**
   - Cada solicitud/reintento genera un `refund_id` (`uuid4`) propio. Un índice único parcial en `ticketing.refund` (`WHERE status IN ('REQUESTED', 'REFUND_IN_PROGRESS')`) garantiza a lo sumo **un refund activo por orden** bajo concurrencia, permitiendo re-solicitar tras `REJECTED` o reintentar tras un `FAILED` definitivo.
2. **Máquina de estados sin ambigüedad en `Ticketing`:**
   - `REQUESTED` → solicitud del cliente pendiente de decisión administrativa (aún no enviada a `Payments`; los tickets siguen `ISSUED` y el inventario `SOLD`).
   - `REQUESTED` → `REFUND_IN_PROGRESS` (al aprobar un `admin`, marcando tickets `REFUND_IN_PROGRESS` y encolando `payments.refund.requested.v1` vía Outbox) o `REQUESTED` → `REJECTED` (los tickets siguen `ISSUED`).
   - Los reembolsos automáticos (`LATE_PAYMENT` y `EVENT_CANCELLED`) nacen directamente en `REFUND_IN_PROGRESS`.
   - `REFUND_IN_PROGRESS` → `COMPLETED` (al llegar `payments.refund.completed.v1`) o `FAILED` (al llegar `payments.refund.failed.v1`).
   - **Pasarela caída vs. fallo definitivo:** en `Payments`, una caída/timeout de la pasarela mantiene el refund en `PENDING` con backoff exponencial (nunca asume `FAILED`), por lo que en `Ticketing` el refund permanece en `REFUND_IN_PROGRESS` sin liberar inventario hasta confirmación. Ante un `FAILED` definitivo de `Payments`, `Ticketing` devuelve los tickets a `ISSUED`, mantiene el inventario ocupado, registra auditoría + alerta `ERROR` y habilita un nuevo intento con un nuevo `refund_id`.
3. **Política configurable y proyección local:**
   - Ventana mínima configurable `REFUND_MIN_HOURS_BEFORE_EVENT` (default `48 h` antes de `event_sale.starts_at`, actualizado por `catalog.event.{published,updated}.v1` sin consultar a `Catalog`).
   - Como el sistema actual no implementa check-in/validación en puerta, la regla de "ticket usado" no aplica todavía; la notificación al cliente se cubre mediante consulta de estado (`GET /refunds`, `GET /refunds/{id}` y ByteTicket Web).
4. **Saga orquestada por `Ticketing`:**
   1. El cliente envía `POST /refunds` (`client`, `Idempotency-Key` obligatoria) con `{order_id, reason}`; queda `REQUESTED` y se registra en `ticketing.refund_audit_log`.
   2. El administrador aprueba (`POST /refunds/{id}/approve`) o rechaza (`POST /refunds/{id}/reject`) con control optimista `version` (`StaleVersion`); toda acción queda auditada en `refund_audit_log`.
   3. Al aprobar, tickets y refund pasan a `REFUND_IN_PROGRESS` y se emite `payments.refund.requested.v1` vía Outbox.
   4. `Payments` ejecuta el reembolso idempotente por `refund_id` y emite `payments.refund.completed.v1` o `failed.v1`.
   5. Al llegar `payments.refund.completed.v1`, en una única transacción atómica (solo para `CUSTOMER_REQUEST` y `EVENT_CANCELLED`): `refund = COMPLETED`, `orders = REFUNDED`, `ticket = REFUNDED`, `seat_allocation = RELEASED`, `zone_hold = RELEASED`, `hold = RELEASED`, `zone_inventory.available += qty`, se emite `ticketing.order.refunded.v1` por Outbox y se invalida la caché de disponibilidad (`AvailabilityCacheInvalidator`).
5. **Cancelación de evento (`catalog.event.cancelled.v1`):**
   - `CatalogEventsHandler._on_cancelled` recorre por lotes acotados (`REFUND_CANCEL_BATCH_SIZE`) todas las órdenes `PAID` del evento: promueve cualquier refund `REQUESTED` a `REFUND_IN_PROGRESS` y crea refunds `EVENT_CANCELLED` para las demás, encolando `payments.refund.requested.v1` de forma idempotente. Si llega un pago tardío sobre un evento ya `CANCELLED`, se auto-reembolsa automáticamente.
6. **Observabilidad y conciliación:**
   - Métrica Prometheus `ticketing_refunds_total{status,kind}` y logs JSON con `refund_id`, `order_id` y `trace_id` (ADR 013). La conciliación bancaria diaria contra reportes externos queda diferida como extensión operativa futura.

**Implicancias:**

- Positivas: dinero, tickets e inventario nunca quedan inconsistentes (se preserva `capacity = available + held + sold` y 0 dobles ventas); el flujo es 100% auditable, idempotente y reutiliza el `RefundService` de `Payments` sin duplicación.
- Negativas / riesgos: una orden con varios asientos se devuelve completa (sin devolución parcial en esta iteración); el consumo de `ticketing.order.refunded.v1` en `recommendation` queda como follow-up.

**Criterio de verificación:** (1) solicitar dos veces o en paralelo la devolución de la misma orden produce un único refund activo; (2) un refund aprobado llega una única vez a la pasarela aunque el mensaje se reintente; (3) asientos, `zone_hold`, `hold` y cupo de zona solo se liberan tras `COMPLETED`, preservando `capacity = available + held + sold`; (4) con pasarela caída el refund sigue `REFUND_IN_PROGRESS` sin liberar inventario, y ante `FAILED` los tickets vuelven a `ISSUED` con alerta y auditoría; (5) rechazar una solicitud deja tickets `ISSUED` y permite nueva solicitud; (6) cancelar un evento genera devoluciones automáticas idempotentes por lotes para todas las órdenes `PAID` (promoviendo `REQUESTED` previos); (7) cada solicitud, aprobación, rechazo, cancelación y cierre tiene su registro en `refund_audit_log`.

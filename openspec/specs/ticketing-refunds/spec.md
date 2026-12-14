# ticketing-refunds Specification

## Purpose

Define el comportamiento funcional, transaccional, de concurrencia, de auditoría y de Saga distribuida para el flujo de devoluciones de órdenes en `Ticketing` (ADR 008 rev. 2 y ADR 009): solicitud idempotente del cliente, aprobación o rechazo por administrador, liberación íntegra de inventario solo al completarse en `Payments`, recuperación ante `FAILED`, reembolsos automáticos por lotes ante cancelación de evento y observabilidad.

## Requirements

### Requirement: Solicitud idempotente de devolución por parte del cliente
`Ticketing` SHALL exponer `POST /refunds` (rol `client` verificado en defensa en profundidad, con `Idempotency-Key` obligatoria) creando un reembolso en `REQUESTED` solo para órdenes `PAID` propias, sin otro reembolso activo y cumpliendo `REFUND_MIN_HOURS_BEFORE_EVENT` (default `48` h). Mientras esté `REQUESTED`, tickets e inventario permanecen intactos.

#### Scenario: Solicitud válida crea refund en REQUESTED sin liberar inventario
- **GIVEN** un cliente dueño de una orden `PAID` cuyo evento comienza en más de 48 horas
- **WHEN** envía `POST /refunds` con `Idempotency-Key: "ref-1"` y `{"order_id": "<id>", "reason": "No puedo asistir"}`
- **THEN** responde HTTP 201 con `status = "REQUESTED"`, registra auditoría en `refund_audit_log`, los tickets siguen `ISSUED` y `hold`/`seat_allocation`/`zone_hold` permanecen `SOLD`

#### Scenario: Idempotencia y concurrencia ante doble solicitud
- **GIVEN** un cliente dueño de una orden `PAID`
- **WHEN** reenvía `POST /refunds` con la misma `Idempotency-Key` (o lanza dos solicitudes paralelas con claves distintas sobre la misma orden)
- **THEN** existe exactamente un solo refund activo en `ticketing.refund` (la misma clave devuelve la respuesta almacenada; una clave distinta concurrente o posterior responde HTTP 409 `REFUND_ALREADY_ACTIVE`)

#### Scenario: Rechazo por ventana de política (incluyendo eventos reprogramados)
- **GIVEN** un evento cuya fecha `starts_at` proyectada (o actualizada por `catalog.event.updated.v1`) ocurre en menos de `REFUND_MIN_HOURS_BEFORE_EVENT` horas
- **WHEN** el cliente solicita `POST /refunds`
- **THEN** responde HTTP 409 `REFUND_WINDOW_CLOSED` sin crear reembolso

#### Scenario: Cliente ajeno, orden no pagada o rol no autorizado
- **WHEN** un usuario intenta `POST /refunds` con rol distinto de `client`, sobre una orden de otro usuario o sobre una orden en estado distinto de `PAID`
- **THEN** `Ticketing` responde HTTP 403 (rol), HTTP 404 (orden ajena) o HTTP 409 (estado inválido) sin crear reembolso

### Requirement: Aprobación y rechazo administrativo auditado con control optimista
`Ticketing` SHALL exponer `POST /refunds/{refund_id}/approve` y `POST /refunds/{refund_id}/reject` exclusivamente para el rol `admin` (verificado por `Ticketing` además del Gateway), aplicando control optimista por `version` y registrando cada decisión en `ticketing.refund_audit_log`.

#### Scenario: Administrador aprueba devolución e inicia Saga hacia Payments
- **GIVEN** un refund en estado `REQUESTED`
- **WHEN** un `admin` invoca `POST /refunds/{refund_id}/approve`
- **THEN** en una única transacción el refund pasa a `REFUND_IN_PROGRESS`, los tickets de la orden pasan a `REFUND_IN_PROGRESS`, se inserta `payments.refund.requested.v1` en `ticketing.outbox` y se audita `APPROVED` en `refund_audit_log`; el inventario sigue `SOLD` hasta confirmación

#### Scenario: Administrador rechaza devolución y permite nueva solicitud
- **GIVEN** un refund en estado `REQUESTED`
- **WHEN** un `admin` invoca `POST /refunds/{refund_id}/reject` con `{"reason": "Fuera de política"}`
- **THEN** el refund pasa a `REJECTED`, los tickets continúan `ISSUED`, el inventario permanece `SOLD`, se audita `REJECTED`, y el cliente puede crear posteriormente un nuevo refund con un nuevo `refund_id`

#### Scenario: Aprobación o rechazo duplicado, estado inválido o carrera concurrente
- **GIVEN** un refund que ya dejó de estar en `REQUESTED` (o dos decisiones concurrentes de `admin` / cancelación)
- **WHEN** se invoca `/approve` o `/reject`
- **THEN** la operación conflictiva responde HTTP 409 `REFUND_INVALID_STATE` sin emitir duplicados al Outbox

#### Scenario: Usuario sin rol admin intenta aprobar o rechazar
- **WHEN** un `client` o `event_owner` invoca `/approve` o `/reject` directamente en `Ticketing`
- **THEN** responde HTTP 403 Forbidden

### Requirement: Cierre de Saga, liberación íntegra de inventario y recuperación ante FAILED
Al recibir `payments.refund.completed.v1`, `Ticketing` SHALL actuar solo si `refund.status == REFUND_IN_PROGRESS`, completando el reembolso y —para `CUSTOMER_REQUEST` y `EVENT_CANCELLED`— liberando atómicamente `hold`, `seat_allocation`, `zone_hold` y `zone_inventory`, marcando `orders` y `ticket` como `REFUNDED`, emitiendo `ticketing.order.refunded.v1` e invalidando caché de disponibilidad.

#### Scenario: Reembolso completado libera asiento, zona y hold preservando invariantes SQL
- **GIVEN** una orden `PAID` con 1 asiento numerado y 2 entradas de zona cuyo refund (`CUSTOMER_REQUEST`) está en `REFUND_IN_PROGRESS`
- **WHEN** llega `payments.refund.completed.v1` para ese `refund_id`
- **THEN** en una transacción `refund = COMPLETED`, `orders = REFUNDED`, `ticket = REFUNDED`, `seat_allocation = RELEASED`, `zone_hold = RELEASED`, `hold = RELEASED`, `zone_inventory.available` suma 2 (`capacity = available + held + sold`), se emite `ticketing.order.refunded.v1` y se invalida la caché de disponibilidad

#### Scenario: Pasarela caída mantiene REFUND_IN_PROGRESS sin liberar inventario
- **GIVEN** un refund en `REFUND_IN_PROGRESS` cuya pasarela en `Payments` falla por timeout o indisponibilidad
- **WHEN** `Payments` mantiene el refund `PENDING` con backoff exponencial
- **THEN** en `Ticketing` el refund permanece `REFUND_IN_PROGRESS` y el inventario sigue ocupado hasta recibir `completed`

#### Scenario: Fallo definitivo (payments.refund.failed.v1) revierte tickets a ISSUED y permite reintento
- **GIVEN** un refund en estado `REFUND_IN_PROGRESS`
- **WHEN** llega `payments.refund.failed.v1` (error definitivo de `Payments`)
- **THEN** el refund pasa a `FAILED`, los tickets de la orden vuelven a `ISSUED`, el inventario permanece ocupado, se registra auditoría `FAILED` + log `ERROR` de alerta, y puede crearse un nuevo intento de reembolso con nuevo `refund_id`

#### Scenario: Redelivery de payments.refund.completed.v1 es idempotente
- **WHEN** el mismo `payments.refund.completed.v1` se entrega dos veces
- **THEN** el inventario y los cupos de zona se restituyen exactamente una vez sin inflar `zone_inventory.available`

### Requirement: Devoluciones automáticas en lote ante cancelación de evento
Al procesar `catalog.event.cancelled.v1`, `Ticketing` SHALL procesar por lotes acotados (`REFUND_CANCEL_BATCH_SIZE`) todas las órdenes `PAID` del evento: promoviendo a `REFUND_IN_PROGRESS` cualquier refund `REQUESTED` existente y creando refunds `EVENT_CANCELLED` en `REFUND_IN_PROGRESS` con `payments.refund.requested.v1` en Outbox para las demás, sin duplicados.

#### Scenario: Cancelación de evento promueve REQUESTED y reembolsa todas las órdenes PAID
- **GIVEN** un evento con 2 órdenes `PAID` sin refund, 1 orden `PAID` con refund `REQUESTED` y 1 orden `FAILED`
- **WHEN** llega `catalog.event.cancelled.v1` (incluso ante redelivery)
- **THEN** el evento pasa a `CANCELLED`, el refund `REQUESTED` se promueve a `REFUND_IN_PROGRESS`, las otras 2 órdenes `PAID` crean sendos refunds `EVENT_CANCELLED` en `REFUND_IN_PROGRESS`, se encolan exactamente 3 `payments.refund.requested.v1` y la orden `FAILED` no genera reembolso

#### Scenario: Pago exitoso que llega después de cancelado el evento se auto-reembolsa
- **GIVEN** una orden `PENDING_PAYMENT` cuyo evento ya está `CANCELLED` en `event_sale`
- **WHEN** llega `payments.payment.succeeded.v1` para esa orden
- **THEN** la orden no queda vendida para el evento cancelado y se dispara automáticamente un reembolso `EVENT_CANCELLED` en `REFUND_IN_PROGRESS` hacia `Payments`

### Requirement: Consulta paginada y observabilidad de devoluciones
`Ticketing` SHALL exponer `GET /refunds` (paginado con `page`/`page_size` y filtro `?status=`) y `GET /refunds/{refund_id}`, devolviendo HTTP 404 cuando un `client` intenta consultar un refund ajeno, y registrando métricas Prometheus `ticketing_refunds_total{status,kind}` junto a logs JSON con `refund_id`, `order_id` y `trace_id`.

#### Scenario: Aislamiento por propietario, paginación y visibilidad admin
- **GIVEN** devoluciones de Alice y Bob
- **WHEN** Alice consulta `GET /refunds?page=1&page_size=10` recibe solo las suyas paginadas; al consultar `GET /refunds/{id_de_bob}` recibe HTTP 404; cuando un `admin` consulta `GET /refunds?status=REQUESTED` recibe todas las pendientes
- **THEN** se preserva la privacidad de IDs, el control de acceso y el formato paginado

# Tasks — `11-refunds-saga`

## 0. Coordinación con `12-virtual-waiting-room`

- [ ] 0.1 Confirmar que `E3-feature/12-virtual-waiting-room` (migración `0007_event_sale_requires_queue.py`) ya fue mergeada a `Development`, sincronizar `E3-feature/11-refunds-saga` con `origin/Development` y verificar que no haya doble *head* en Alembic antes de crear `0008`.

## 1. ADR 008 rev. 2, contrato OpenAPI y migración `0008`

- [ ] 1.1 Actualizar `docs/adr/008-Devoluciones.md` a **Aceptado (rev. 2)** documentando: alcance por orden completa (1:1 con `Payments`), `refund_id = uuid4()` + índice único parcial, semántica `REQUESTED` vs `REFUND_IN_PROGRESS`, recuperación ante `FAILED` (tickets vuelven a `ISSUED`), ausencia de push/check-in y diferimiento de conciliación bancaria.
- [ ] 1.2 Ampliar `docs/api/ticketing.openapi.yaml` con `POST /refunds`, `GET /refunds` (paginado `page`/`page_size`, `?status=`), `GET /refunds/{refund_id}`, `POST /refunds/{refund_id}/approve`, `POST /refunds/{refund_id}/reject` y esquemas; actualizar `docs/api/README.md` y validar con `openapi-spec-validator`.
- [ ] 1.3 Crear migración `src/backend/ticketing/alembic/versions/0008_refunds_workflow_and_audit.py` (`down_revision = "0007"`, sin `DEFAULT now()`): `event_sale.starts_at`, extensión de `refund` + migración de `REQUESTED` previos a `REFUND_IN_PROGRESS` + índice único parcial `uq_refund_active_order`, nuevos `CHECK` en `orders.status` y `ticket.status`, y tabla `refund_audit_log`; escribir test en `src/backend/tests/ticketing/test_migration_refunds.py`.

## 2. Dominio puro: `Refund`, `Order`, `Hold` y `Ticket` (TDD)

- [ ] 2.1 Extender `src/backend/tests/ticketing/test_domain_refund.py` (en rojo): `refund_id` único por intento, transiciones `REQUESTED` → `REFUND_IN_PROGRESS` → `COMPLETED` | `FAILED`, `REQUESTED` → `REJECTED`, `OrderStatus.PAID` → `REFUNDED`, `Hold.release_after_refund()` (`SOLD` → `RELEASED`), `TicketStatus` (`ISSUED` ↔ `REFUND_IN_PROGRESS` → `REFUNDED`) y pureza de dominio.
- [ ] 2.2 Actualizar `ticketing_app/domain/refund.py`, `order.py`, `hold.py`, `ticket.py` y `errors.py`; verificar tests de dominio en verde.

## 3. Casos de uso, fakes/puertos, Saga y cancelación por lotes (TDD)

- [ ] 3.1 Actualizar `ticketing_app/application/ports.py`, `src/backend/tests/ticketing/fakes_ticketing.py`, `test_app_fakes.py`, `test_app_ports.py` y los tests de pago tardío (`test_payment_events.py`, `test_payment_events_pg.py`) para la nueva semántica `REFUND_IN_PROGRESS` en `LATE_PAYMENT` y `starts_at` en `catalog_contract.py`.
- [ ] 3.2 Escribir en rojo tests de aplicación en `src/backend/tests/ticketing/test_app_refund_service.py`:
  - Solicitud válida (`REQUESTED`, tickets `ISSUED`, inventario `SOLD`, auditoría), idempotencia con `Idempotency-Key`, rechazo `409 REFUND_ALREADY_ACTIVE`, ventana 48 h (incluyendo `starts_at` actualizado por `catalog.event.updated.v1`), acceso ajeno (`404`) y orden no `PAID` (`409`).
  - Aprobación (`REFUND_IN_PROGRESS`, tickets `REFUND_IN_PROGRESS`, Outbox `payments.refund.requested.v1`, auditoría) y rechazo (`REJECTED`, tickets `ISSUED`, permite re-solicitar), rechazo `409` en doble aprobación/rechazo y carreras con `StaleVersion`.
  - Cierre de Saga en `PaymentEventsHandler`: `completed` marca `orders`/`ticket` `REFUNDED`, libera `hold` + `seat_allocation` + `zone_hold` + `zone_inventory`, emite `ticketing.order.refunded.v1` e invalida caché; `failed` devuelve tickets a `ISSUED`, mantiene inventario `SOLD`, audita y loguea `ERROR`; redelivery idempotente; pago tardío sobre evento `CANCELLED` auto-reembolsa.
  - Cancelación masiva en `CatalogEventsHandler._on_cancelled`: lotes acotados (`REFUND_CANCEL_BATCH_SIZE`), promueve `REQUESTED` existentes y crea refunds `EVENT_CANCELLED` sin duplicados.
- [ ] 3.3 Implementar `ticketing_app/application/refund_service.py`, actualizar `catalog_contract.py`, `catalog_events_handler.py` (incluyendo `UpdatedEvent` → `starts_at` y cancelación por lotes) y `payment_events_handler.py`; verificar tests en verde.

## 4. Adaptadores PostgreSQL, API REST, observabilidad e invariantes (TDD)

- [ ] 4.1 Escribir en rojo tests en `src/backend/tests/ticketing/test_refunds_pg.py` y `test_api_refunds.py`:
  - Persistencia real en esquema `ticketing`, concurrencia real (dos `POST /refunds` paralelos sobre la misma orden → 1 solo refund por `uq_refund_active_order`), **invariantes SQL tras `COMPLETED`** (`capacity = available + held + sold` y 0 dobles asignaciones activas, pudiendo volver a retener y comprar el asiento liberado).
  - API REST: `Idempotency-Key`, validación JWT y rol en defensa en profundidad (`client`/`admin`), `403`, `404` ajeno, `409`, paginación en `GET /refunds`, métrica `ticketing_refunds_total` en `/metrics`, log JSON con `refund_id` y alineación con `docs/api/ticketing.openapi.yaml`.
- [ ] 4.2 Implementar adaptadores PostgreSQL (`orders.py`, `refund_audit.py`, liberación de `hold`/`seat_allocation`/`zone_hold`/`zone_inventory` en `inventory.py` y `hold_repository.py`, `starts_at` en `catalog_projection.py`), rutas HTTP en `infrastructure/api/routes/refunds.py`, métricas Prometheus y wiring en `ticketing_app/main.py`; verificar tests en verde.

## 5. Integración en API Gateway, ByteTicket Web y demo admin (TDD)

- [ ] 5.1 Escribir en rojo tests en `src/backend/tests/gateway/test_gateway_refund_routes.py` verificando RBAC (`POST /refunds` solo `client`, `GET /refunds*` `client`/`admin`, `/approve` y `/reject` solo `admin`, propagación de `Authorization`, `Idempotency-Key` y `traceparent`).
- [ ] 5.2 Registrar las 5 rutas de `/refunds` en `gateway_app/infrastructure/route_table.py`; verificar tests del Gateway en verde.
- [ ] 5.3 Escribir en rojo tests en `src/frontend/tests/test_refunds.py`: solicitar devolución desde **Mis tickets** (con `Idempotency-Key`) y mostrar estado (`REQUESTED`, `REFUND_IN_PROGRESS`, `COMPLETED`, `REJECTED`, `FAILED`).
- [ ] 5.4 Actualizar `GatewayPort`, `HttpxGatewayClient`, `purchase.py` y `tickets.html` en `src/frontend/`; verificar suite del frontend en verde.
- [ ] 5.5 Crear colección `bruno/03-refunds/` y script `scripts/e2e_refund.sh` para demostrar el flujo completo de punta a punta (cliente solicita → admin aprueba → Payments reembolsa → asiento vuelve a estar disponible).

## 6. Verificación Integral y Cierre

- [ ] 6.1 Correr `scripts/test.sh` / `scripts\test.bat` completo (Ruff, `import-linter`, 5 contratos OpenAPI, suite completa de backend incluyendo integración PostgreSQL/RabbitMQ y suite completa de frontend) y verificar `scripts/e2e_refund.sh`.
- [ ] 6.2 Actualizar `README.md` y `docs/bitacora.md`, crear Issue de GitHub (*Lane Code*), archivar `11-refunds-saga` con `openspec archive` y abrir PR hacia `Development`.

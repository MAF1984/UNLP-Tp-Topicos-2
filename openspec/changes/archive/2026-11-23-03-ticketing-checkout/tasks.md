# Tasks

Convenciones:

- Todo se ejecuta en Docker. Abreviatura: `pytest-T` = `docker compose run --rm ticketing pytest tests/<archivo>` y `pytest-P` = lo mismo con el servicio `payments` (los tests viven en `src/backend/tests/`, ver 1.5).
- Ciclo TDD: cada tarea de test se marca hecha cuando **falla por la razón esperada** (ruta inexistente, `NotImplementedError`, `ImportError`); la tarea de implementación que la sigue se marca hecha cuando pasa en verde.
- Las referencias `ADR`/`D<n>` apuntan a `design.md`; los escenarios, a `specs/`.
- Ningún cambio en el código de Identity ni de Catalog: solo puertos y fakes.

## 1. Andamiaje y arnés de pruebas

- [x] 1.1 Crear el esqueleto `src/backend/ticketing/` y `src/backend/payments/` (`main.py`, `app/{domain,application,infrastructure}/`, `Dockerfile`, `requirements.txt`) replicando `gateway/`; verificar con `docker compose build ticketing payments`.
- [x] 1.2 Agregar `ticketing` y `payments` a `docker-compose.yml` (sin puertos publicados, healthcheck `/health`, dependen de Postgres y RabbitMQ); verificar con `docker compose config` y que `docker compose ps` muestre ambos `healthy`.
- [x] 1.3 Crear `docker/init-db/02-service-roles.sql` con los roles `ticketing_svc` y `payments_svc` limitados a su esquema; verificar con `psql` que cada rol lee su esquema y recibe `permission denied` en el ajeno.
- [x] 1.4 Configurar Alembic por servicio con tabla de versiones en su propio esquema y una migración base vacía; verificar con `alembic upgrade head` y `alembic downgrade base` en ambos servicios.
- [x] 1.5 Armar el arnés de pytest: base `ticketera_test`, fixtures de motor async (pool de 50), fábrica de app con `FakeIdentityAdapter` y `FakeClock`, limpieza entre tests, y los tests montados en `/app/tests` de ambos servicios; verificar con un test de humo que haga `SELECT 1` y pase en `pytest-T` y `pytest-P`.
- [x] 1.6 Redactar los contratos OpenAPI *contract-first* de Ticketing (`/holds`, `/orders`) y de Payments (`/payments`, `/webhooks/gateway`) con los códigos de D13; verificar con `openapi-spec-validator` sin errores.
- [x] 1.7 Configurar Ruff para los servicios nuevos; verificar con `docker compose exec gateway ruff check .` (o `docker compose run --rm ticketing ruff check .`) sin errores.

## 2. Tests en rojo: concurrencia e idempotencia (Ticketing)

- [x] 2.1 Escribir el helper `assert_inventory_invariants` (SQL: a lo sumo 1 asignación activa por asiento y `capacity = available + held + sold` por zona) y su test contra datos sembrados a mano; verificar que el helper pase con datos válidos y falle con datos corrompidos a propósito.
- [x] 2.2 Escribir `test_holds_seat_concurrency.py`: 100 tareas con `asyncio.gather` piden el mismo asiento → exactamente 1 `201` y 99 `409 SEAT_UNAVAILABLE`, 1 asignación activa; verificar con `pytest-T` que falla en rojo.
- [x] 2.3 Agregar a ese archivo: asiento `SOLD` → 409; hold vencido no tomado por el job → el nuevo cliente recibe 201 y el anterior queda `EXPIRED`; verificar en rojo.
- [x] 2.4 Agregar el caso multi-asiento: pedir `[A1, A2]` con A2 ocupado → 409 y A1 no queda retenido; dos holds cruzados `[A1,A2]` y `[A2,A1]` en paralelo sin deadlock; verificar en rojo.
- [x] 2.5 Escribir `test_holds_zone_concurrency.py`: zona de capacidad 50 y 200 solicitudes de 1 entrada → 50 `201`, 150 `409 ZONE_SOLD_OUT`, `available = 0` e invariante; más zona con 1 disponible pidiendo 2 → 409 sin cambios; verificar en rojo.
- [x] 2.6 Escribir `test_idempotency_holds.py` sobre `POST /holds`: sin header → `422 IDEMPOTENCY_KEY_REQUIRED`; misma clave y payload → misma respuesta almacenada; payload distinto → `422 IDEMPOTENCY_KEY_REUSED`; request en curso → `409 IDEMPOTENCY_IN_PROGRESS` con `Retry-After`; clave de otro usuario es independiente; clave vencida a las 24 h (con `FakeClock`) se procesa como nueva; verificar en rojo.
- [x] 2.7 Escribir `test_idempotency_orders.py` sobre `POST /orders` con `FakePaymentsClient` contador: misma clave 10 veces en paralelo → 1 orden, 1 llamada de cobro y respuestas `202` o `409 IDEMPOTENCY_IN_PROGRESS`; verificar en rojo.
- [x] 2.8 Agregar en ese archivo: con el breaker abierto → `503 PAYMENTS_UNAVAILABLE` sin orden ni extensión del hold, y reintentar la misma clave con Payments recuperado → `202` con una sola orden; verificar en rojo.
- [x] 2.9 Escribir `test_stale_version.py`: `DELETE /holds/{id}` con `If-Match` desactualizado → `409 STALE_VERSION`; liberación y expiración simultáneas aplican una sola; verificar en rojo. **Cerrada en 10.10** (`ExpirationService`): los tres tests pasan.
- [x] 2.10 Escribir `test_orders_state.py` con los escenarios de `ticketing-orders-idempotency` restantes (hold ajeno `404 HOLD_NOT_FOUND`, hold vencido `409 HOLD_EXPIRED`, segunda extensión `409 HOLD_ALREADY_EXTENDED`, `GET /orders/{id}` `200` y `404`); verificar en rojo.
- [x] 2.11 Escribir los tests de límites (`7` asientos y `9` entradas → `422 LIMIT_EXCEEDED`) y de asiento inexistente (`404 SEAT_NOT_FOUND`); verificar en rojo.

## 3. Dominio de Ticketing

- [x] 3.1 Test primero y luego implementar los value objects (`Identity`, `Money`, identificadores) y los errores de dominio (`SeatUnavailable`, `ZoneSoldOut`, `StaleVersion`, `LimitExceeded`, `HoldExpired`, `HoldAlreadyExtended`); verificar con tests unitarios en verde.
- [x] 3.2 Test de tabla de transición y luego la máquina de estados de asignación (`HELD→SOLD|EXPIRED|RELEASED`, `SOLD→RELEASED`, el resto rechazado); verificar en verde.
- [x] 3.3 Test de tabla de transición y luego la máquina de estados de la orden (`PENDING_PAYMENT→PAID|FAILED|EXPIRED|FAILED_LATE_PAYMENT`, finales rechazados); verificar en verde.
- [x] 3.4 Test y luego el agregado `Hold`: TTL de 10 min, `held_until` evaluado contra `Clock`, extensión única de +3 min, límites 6/8, incremento de `version`; verificar en verde.
- [x] 3.5 Test y luego el agregado `Order` y la función pura que decide ante `payment.succeeded` según tabla de D10 (PAID, readquirir, `FAILED_LATE_PAYMENT`, ignorar); verificar en verde con un caso por fila de la tabla.
- [x] 3.6 Test y luego `Refund` con `refund_id` determinístico a partir de `order_id` (misma entrada, mismo id); verificar en verde.
- [x] 3.7 Test de pureza del dominio: ningún módulo de `domain/` importa `fastapi`, `sqlalchemy`, `sqlmodel`, `httpx`, `redis` ni `aio_pika`; verificar que pase y que falle si se agrega un import prohibido de prueba.

## 4. Puertos, fakes y casos de uso de Ticketing

- [x] 4.1 Declarar en `application/ports.py` los puertos de D1 (`UnitOfWork`, `InventoryStrategy`, `HoldRepository`, `OrderRepository`, `RefundRepository`, `IdempotencyStore`, `PaymentsClient`, `IdentityPort`, `Outbox`, `InboxGuard`, `Clock`); verificar que cada uno sea `ABC` con un test que falle al instanciarlo. **La interfaz de `PaymentsClient` debe coincidir con lo que asumen los tests de 2.7/2.8** (`make_fake_payments_client` en `tests/support_ticketing.py`): `async create_payment(*, order_id, amount_minor, currency) -> dict` y estado del breaker consultable antes de persistir (el fake lo simula con el atributo `circuit_open`); además `create_app` acepta `payments_client=` y `Clock` se usa en todos los puertos de tiempo (D1). Si la interfaz real cambia, se actualizan tests y fake en la misma tarea, sin debilitar las aserciones.
- [x] 4.2 Implementar los fakes en memoria para tests de aplicación (`FakeClock`, `FakeIdentityAdapter`, `FakePaymentsClient` guionable y contador, repositorios y almacén de idempotencia en memoria); verificar con tests que cada fake cumpla el contrato de su puerto. (`FakeIdentityAdapter` se retiró en 13.1: la identidad es el JWT de Identity.)
- [x] 4.3 Test y luego `hold_service` (crear, liberar, expirar) con fakes y `InventoryStrategy` por tipo de sección; verificar en verde que no distinga la modalidad.
- [x] 4.4 Test y luego `order_service` con fakes: consultar el breaker antes de persistir, persistir orden + extender hold + completar clave, llamar a Payments fuera de transacción, `202`; verificar en verde los escenarios del requisito de orden.
- [x] 4.5 Test y luego el caso "falla de la llamada tras persistir": con una falla transitoria la orden sigue `PENDING_PAYMENT`, respuesta `202`, hold sin liberar; con un rechazo definitivo 4xx de Payments (`PaymentsRejected`) la orden pasa a `FAILED` con motivo y detalle, el hold se libera con su inventario, se registra `ticketing.order.failed.v1` y no se reintenta; verificar en verde.

## 5. Adaptadores PostgreSQL: inventario y holds

- [x] 5.1 Migración Alembic con `inventory_section`, `seat`, `zone_inventory` (`CHECK`), `hold` (con `currency`), `seat_allocation` (con `unit_price_minor`) con el índice único parcial `uq_seat_active` y `zone_hold` (con `unit_price_minor`), donde `currency` y `unit_price_minor` son la copia del precio del hold (D4) y son `NULL`-ables a nivel de base por los `INSERT` de los tests (el precio se guarda por línea y `InventoryStrategy.quote()` lo toma de `inventory_section.price_minor` y `currency` solo al crear el hold); verificar con `\d ticketing.seat_allocation` y que un INSERT duplicado activo falle.
- [x] 5.2 Implementar `SeatInventory` (ordenar ids, expirar vencidos, INSERT, traducir la violación de unicidad en `SeatUnavailable`); verificar en verde 2.2, 2.3 y 2.4.
- [x] 5.3 Implementar `ZoneInventory` (decremento atómico condicional + `zone_hold`, `ZoneSoldOut`); verificar en verde 2.5.
- [x] 5.4 Implementar `HoldRepository` y `UnitOfWork` sobre SQLAlchemy 2 async usado como Core con SQL explícito (sin ORM) y mapeo manual fila↔dominio, con lock optimista por `version`; verificar en verde 2.9 (parte repositorio) y que SQLAlchemy no aparezca en `domain/`.
- [x] 5.5 Implementar rutas `POST /holds` y `DELETE /holds/{id}` (`If-Match`), el envelope de error `{code,message,request_id}`, el middleware de `X-Request-ID` con bitácora (ADR 005) y `HeaderIdentityAdapter` (401 sin headers, 403 sin rol `CUSTOMER`, propiedad por usuario); verificar en verde 2.2–2.5, 2.9 y 2.11.
- [x] 5.6 Implementar `catalog_seed_fake` y el script de siembra con el evento de ejemplo de D3; documentar en `src/backend/ticketing/README.md` el contrato de headers de identidad y de `catalog.event.published.v1`; verificar corriendo el script y consultando el inventario sembrado.
- [x] 5.7 Agregar una prueba de humo de latencia de `POST /holds` (p95 menor a 400 ms con el mock, sin concurrencia extrema); verificar que el test mida y pase.

## 6. Idempotencia en PostgreSQL

- [x] 6.1 Migración de `idempotency_key` (PK `(user_id, method, route, key)`, `locked_until`); verificar con `\d`.
- [x] 6.2 Implementar `IdempotencyStore` Postgres: `begin` en transacción propia con `ON CONFLICT DO NOTHING`, comparación de hash, `complete`, `release`, retoma de `IN_PROGRESS` vencido; verificar con tests de integración de cada rama.
- [x] 6.3 Implementar la dependencia/middleware FastAPI que envuelve las mutaciones (retención de 24 h, `Retry-After`, no almacenar 5xx/503); verificar en verde 2.6.
- [x] 6.4 Test y luego la limpieza de claves de más de 24 h dentro del ciclo de fondo; verificar en verde.
- [x] 6.5 Test de que la idempotencia funciona sin ninguna conexión a Redis (el servicio arranca sin `REDIS_*`); verificar en verde.

## 7. Outbox e inbox

- [x] 7.1 Escribir tests en rojo: el evento se guarda en la misma transacción que el cambio de estado (rollback → sin evento), el relay publica y marca `published_at`, un corte entre commit y publicación no pierde el evento, dos relays en paralelo no duplican (`SKIP LOCKED`); verificar en rojo.
- [x] 7.2 Migración de `outbox` e `inbox` (`PRIMARY KEY (message_id, consumer)`) en `ticketing`; verificar con `\d`.
- [x] 7.3 Implementar `Outbox` e `InboxGuard` sobre el `UnitOfWork` con el envelope de D9; verificar en verde los tests de atomicidad y de inbox duplicado.
- [x] 7.4 Implementar el relay de polling (cada 1 s, `FOR UPDATE SKIP LOCKED`) con un publicador fake; verificar en verde 7.1.
- [x] 7.5 Implementar el publicador RabbitMQ con *publisher confirms* y la topología (exchange `topic`, colas *quorum*, cola de espera y DLQ); verificar con un test de integración contra `rabbitmq` de Compose: publicar y consumir un evento.
- [x] 7.6 Implementar la base de consumidores con reintento y backoff (máximo 5 intentos) y DLQ; test: un mensaje entregado 3 veces produce un solo efecto y uno que falla 5 veces termina en DLQ; verificar en verde.

## 8. Payments: dominio, mock de pagos y reembolsos

- [x] 8.1 Escribir tests en rojo del `MockPaymentGateway`: `success`, `reject`, `timeout` (resuelve a `succeeded` o `failed` según config), `late_confirmation`, y que dos `charge` con la misma clave registren **un** cobro en el libro; verificar en rojo con `pytest-P`.
- [x] 8.2 Test y luego la máquina de estados de pago (`PENDING→SUCCEEDED|FAILED|UNKNOWN`, `UNKNOWN→SUCCEEDED|FAILED`, `SUCCEEDED→REFUNDED`) y la entidad `Refund`; verificar en verde.
- [x] 8.3 Declarar los puertos de Payments (`PaymentGatewayPort`, `PaymentRepository`, `RefundRepository`, `Outbox`, `InboxGuard`, `Clock`); verificar que sean `ABC`.
- [x] 8.4 Implementar `MockPaymentGateway` configurable por `MOCK_GATEWAY_BEHAVIOR`, `MOCK_TIMEOUT_RESOLVES_TO`, `GATEWAY_TIMEOUT_S` y `MOCK_LATE_DELAY_S`; verificar en verde 8.1.
- [x] 8.5 Migración de `payment`, `refund`, `webhook_event`, `outbox` e `inbox` en `payments`; verificar con `\d`. La migración `0004` agrega `attempts` y `next_attempt_at` a `refund` y el índice único parcial `uq_refund_active` (un refund no `FAILED` por pago).
- [x] 8.6 Test y luego `POST /payments`: `201` (éxito, rechazo, pendiente), `202` ante `UNKNOWN`, `200` en repetición, `422 IDEMPOTENCY_KEY_REUSED`, llamada a la pasarela fuera de transacción con `asyncio.wait_for`; verificar en verde.
- [x] 8.7 Test y luego `GET /payments/{id}` (`200`/`404 PAYMENT_NOT_FOUND`) y la publicación por Outbox de `payments.payment.succeeded.v1` y `failed.v1`; verificar en verde.
- [x] 8.8 Test y luego el job de resolución de `UNKNOWN` por `lookup(idempotency_key)` (cada 10 s): pasa a `SUCCEEDED`/`FAILED`, publica el evento y registra un único cobro; verificar en verde.
- [x] 8.9 Test y luego `POST /webhooks/gateway`: firma HMAC válida → `200`; firma inválida o fuera de ventana → `401` sin efecto; mismo `event_id` repetido 5 veces → un solo cambio de estado; y la `late_confirmation` del mock entra por el mismo caso de uso; verificar en verde.
- [x] 8.10 Test y luego el consumidor de `payments.refund.requested.v1` en tres pasos (D7): *transacción corta 1* (inbox + `refund` `PENDING`, confirmada), llamada a la pasarela **fuera de transacción** e idempotente por `refund_id`, y *transacción corta 2* (resultado `COMPLETED`/`FAILED` + evento por Outbox). Un `refund` `PENDING` que quedó a medio camino se retoma (`resume_pending`, tras un tiempo de gracia) y se reintenta con el mismo `refund_id`. Reembolso único por `refund_id` aunque el mensaje se repita 3 veces o llegue con otro `message_id`; `refund.completed` en éxito, `refund.failed` con motivo `PAYMENT_NOT_SUCCEEDED` o `PAYMENT_NOT_FOUND` sin llamar a la pasarela; verificar en verde, incluida la concurrencia de dos instancias contra PostgreSQL. Además: backoff exponencial con techo de 5 min (30, 60, 120, 240, 300 s) con log `ERROR` con el `refund_id` al superar 10 intentos sin marcar `FAILED`, y un solo refund activo por pago (índice único parcial; dos solicitudes en paralelo dan un solo reembolso y la otra queda `FAILED` con `REFUND_ALREADY_REQUESTED`).
- [x] 8.11 Test de que ninguna tabla ni log de Payments contiene PAN ni CVV (escaneo de esquema y de logs de la suite); verificar en verde.
- [x] 8.12 Documentar en `src/backend/payments/README.md` las variables del mock, el contrato de eventos y cómo simular cada comportamiento; verificar ejecutando el ejemplo del README con `MOCK_GATEWAY_BEHAVIOR=timeout`.

## 9. Circuit Breaker y cliente de Payments

- [x] 9.1 Escribir tests en rojo con `FakeClock`: abre con tasa de fallos ≥ 50 % en ventana de 20 y mínimo 10 llamadas; 4xx y 2xx (incluido `202 UNKNOWN`) no cuentan; permanece abierto 30 s; semiabierto con 3 permisos de prueba; cierra si las 3 tienen éxito y reabre 30 s si una falla; verificar en rojo.
- [x] 9.2 Implementar `CircuitBreaker` y su decorador de `PaymentsClient` (consulta previa con reserva de permiso, `retry_after` = segundos restantes); verificar en verde 9.1. La interfaz del decorador es la de `PaymentsClient` de 4.1 (`create_payment(*, order_id, amount_minor, currency)`, consulta previa del estado del breaker) y debe coincidir con lo que asumen los tests de 2.7 y 2.8.
- [x] 9.3 Test y luego `PaymentsHttpClient` con `httpx.AsyncClient` dedicado (límite de 50 conexiones, timeout de 6 s, `X-Request-ID`, `Idempotency-Key = order_id`) y clasificación de fallos (timeout, conexión, 5xx); verificar con `httpx.MockTransport`. Debe cumplir la misma interfaz de `PaymentsClient` de 4.1 que asumen los tests de 2.7 y 2.8. Un 4xx es `PaymentsRejected` (definitivo), salvo 408 y 429, que son transitorios y cuentan como fallo.
- [x] 9.4 Exponer los parámetros del breaker por variables de entorno con los valores de D8; verificar con un test de configuración y documentarlos en `src/backend/ticketing/README.md`.

## 10. Órdenes y saga en Ticketing

- [x] 10.1 Migración de `orders`, `ticket` y `refund` (con `payment_attempts`, `next_payment_attempt_at`, `failure_reason` y `failure_detail`), previa a cualquier ruta u adaptador de órdenes; verificar con `\d ticketing.orders` y `alembic upgrade head` / `downgrade -1`.
- [x] 10.2 Implementar `POST /orders` y `GET /orders/{id}` sobre `order_service` con los adaptadores reales (consulta al breaker antes de persistir, transacción única, llamada fuera de transacción); verificar en verde 2.7, 2.8 y 2.10. Un rechazo definitivo 4xx de Payments deja la orden `FAILED` con su motivo (visible en `GET /orders/{id}`), libera el hold y no se reintenta. `DELETE /holds/{id}` sobre un hold con orden responde `409 HOLD_HAS_ORDER` sin cambiar nada (decisión de seguimiento de la sección 10).
- [x] 10.3 Escribir tests en rojo del reintento acotado con `FakeClock` y `FakePaymentsClient`: reintenta con la misma clave, backoff 2/4/8 s con jitter, máximo 3 reintentos, no llama ni consume intento con el breaker abierto y reprograma, corta con hold vencido o con `payment_id` registrado, un reintento tras un pago ya creado recibe `200` sin doble cobro; además, el *claim* adelanta `next_payment_attempt_at` como lease (dos instancias en paralelo no reclaman la misma orden), la llamada a Payments ocurre sin transacción abierta y, si el proceso muere tras el claim, el lease vencido permite reclamarla de nuevo; verificar en rojo.
- [x] 10.4 Implementar `payment_retry_service` y su tarea de fondo en cuatro pasos: (1) consultar el breaker y, si está abierto, reprogramar sin reclamar; (2) transacción corta de *claim* con `FOR UPDATE SKIP LOCKED` que incrementa `payment_attempts`, adelanta `next_payment_attempt_at` como lease y hace commit; (3) llamada a Payments fuera de transacción; (4) segunda transacción corta que guarda `payment_id` o el siguiente `next_payment_attempt_at` con backoff; verificar en verde 10.3. El job solo reclama órdenes `PENDING_PAYMENT`: una orden `FAILED` por rechazo definitivo no se reintenta.
- [x] 10.5 Test y luego el consumidor de `payments.payment.succeeded.v1` a tiempo: hold `SOLD`, orden `PAID`, tickets emitidos y `ticketing.order.paid.v1` por Outbox, con inbox; verificar en verde, incluida la entrega repetida 3 veces.
- [x] 10.6 Test y luego el consumidor de `payments.payment.failed.v1`: hold `RELEASED`, cupo de zona restituido, orden `FAILED`, `ticketing.order.failed.v1`; verificar en verde.
- [x] 10.7 Test y luego el pago tardío: asiento libre → readquirir y `PAID`; asiento vendido a otro → `FAILED_LATE_PAYMENT`, fila `refund` y `payments.refund.requested.v1` con `payment_id` y `refund_id`, una única asignación `SOLD`, sin segundo reembolso ante redelivery; pago exitoso sobre una orden en estado final (`PAID` por otro pago, `FAILED`, `FAILED_LATE_PAYMENT`): orden e inventario sin cambios, `refund` con `refund_id` determinístico, `payments.refund.requested.v1` por Outbox y log con `order_id` y `payment_id`, sin excepción; la redelivery del `payment_id` que ya pagó la orden no genera reembolso; verificar en verde contra PostgreSQL con una compra concurrente de otro cliente.
- [x] 10.8 Test y luego `UNKNOWN`: dentro del TTL la orden sigue `PENDING_PAYMENT` y el hold no se libera; resolución posterior → `PAID`/`FAILED`; vencido el TTL → `EXPIRED` e inventario liberado; éxito posterior → pago tardío; verificar en verde.
- [x] 10.9 Test y luego el consumidor de `payments.refund.completed.v1` y `failed.v1` que solo registra el resultado en `refund`, sin tocar orden ni inventario, e idempotente ante repetición; verificar en verde.
- [x] 10.10 Test y luego el job de expiración (cada 30 s, `pg_try_advisory_xact_lock`, lotes con `SKIP LOCKED`): holds y asignaciones `EXPIRED`, `available += qty`, orden `EXPIRED` con Outbox; verificar en verde y que dos instancias en paralelo no dupliquen el efecto. **La ruta perezosa de D5 (`expire_holds` al reservar) y este job comparten la expiración de la orden: hold, líneas, cupo, orden `PENDING_PAYMENT` → `EXPIRED` y `ticketing.order.failed.v1` por Outbox en la misma transacción; test: un hold expirado por otra reserva deja la orden `EXPIRED` y un `payment.succeeded` posterior entra por pago tardío, no por `UnhandledPaymentState`.** El ciclo también invoca `IdempotencyCleanupService.run_once()` (6.4) para borrar las claves de más de 24 h. El servicio se expone como `ExpirationService` en `ticketing_app/application/expiration_service.py`, con `async run_once()` accesible en `app.state.expiration_service`: es lo que asume el test de 2.9 (liberación y expiración simultáneas).
- [x] 10.11 Test de resolución de `StaleVersion` entre confirmación de pago y expiración simultáneas: gana una y la otra relee y reintenta; verificar en verde contra PostgreSQL. Ampliada: confirmación y expiración corren en paralelo de verdad (12 rondas) y `process_event_retrying` reintenta en el momento un `DeadlockDetectedError` (SQLSTATE 40P01) o una falla de serialización (40001), con un deadlock real de PostgreSQL provocado en un test; el job de expiración reintenta igual.

## 11. Gateway y contratos

- [x] 11.1 Test y luego el ruteo en el Gateway de `/holds` y `/orders` hacia Ticketing, reescribiendo `X-User-Id`, `X-User-Role` y propagando `X-Request-ID`; verificar con un test que un `X-User-Id` enviado por el cliente externo sea descartado. **Reemplazado por 13.2:** el ruteo propio del Gateway se eliminó; hoy son filas de `route_table.py` más `HttpxUpstreamProxy` (Authorization se reenvía y Ticketing valida el JWT).
- [x] 11.2 Tests de contrato: las rutas y los códigos de Ticketing y Payments coinciden con los OpenAPI de 1.6 y los eventos publicados cumplen el envelope de D9; verificar en verde. Implementado: cada servicio sirve exactamente las rutas y métodos de su OpenAPI (comparados contra el esquema que genera la app), el Gateway solo expone rutas documentadas por Ticketing y ninguna de Payments, y los eventos reales de ambos cumplen el envelope de D9 (campos, versión igual al sufijo del tipo, `occurred_at` con zona horaria).
- [x] 11.3 Documentar en `src/backend/gateway/README.md` (o el existente) el contrato de headers internos y el ruteo nuevo; verificar siguiendo el documento con `curl` contra el Gateway.

## 12. Integración y cierre

- [x] 12.1 Prueba de extremo a extremo con Compose (Gateway, Ticketing, Payments, Postgres, RabbitMQ, mock en `success`): hold → orden `202` → `PAID` con tickets, y con el mock en `reject`/`timeout`/`late_confirmation`; verificar que los cuatro recorridos terminen en el estado esperado. Implementado en `scripts/e2e_checkout.sh` + `src/backend/e2e/checkout_flow.py`: success → `PAID` con tickets; reject → `FAILED` con asiento liberado; timeout (resuelve a éxito) → `PAID`; late_confirmation → `PAID` por webhook; y timeout resuelto a fallo → `FAILED`. Verificado en Compose.
- [x] 12.2 Ejecutar los criterios de verificación de los ADR 002 y 009 como suite (100 hilos → 1 éxito; zona 50/200 → 50 holds; misma clave ×10 → 1 orden y 1 cobro; pago tardío con asiento vendido → reembolso y 0 dobles ventas; webhook ×5 → una transición; mensaje redeliverado ×3 → un efecto) y verificar con SQL posterior que no hay dos asignaciones activas por asiento ni violaciones de `capacity = available + held + sold`. Suite `pytest -m adr_criteria` (5 tests de Ticketing y 2 de Payments); se agregó la redelivery ×3 contra PostgreSQL. Las invariantes de inventario se verifican con SQL en los de Ticketing.
- [x] 12.3 Detener `redis` durante la suite de concurrencia y verificar que ningún resultado cambie (0 dobles ventas). Ejecutado con `redis` detenido (`docker compose stop redis`, contenedor ausente): 21 tests de concurrencia en verde y 0 dobles ventas. Nota: Ticketing no usa Redis (la idempotencia está en PostgreSQL, D6), así que la prueba confirma esa independencia.
- [x] 12.4 Medir p95 de `POST /holds` (< 400 ms) y de `POST /orders` sin pasarela (< 800 ms) y registrar los valores en `design.md` o en el README del servicio; verificar que cumplan las metas del ADR 012. Valores en el README de Ticketing: `POST /holds` p95 39–57 ms y `POST /orders` p95 45–76 ms.
- [x] 12.5 Correr `ruff check .` y la suite completa de pytest en Docker; verificar ambos en verde. Verificado en Docker: `ruff check .` limpio; Ticketing 392 passed, Payments 128 passed, Gateway 32 passed (CI reproducido desde la raíz).
- [x] 12.6 Pasar los ADR 009 y 011 a *Aceptado* (con fecha) y, si el diseño final lo exige, anotar el desvío del ADR 010; verificar que el encabezado de cada ADR refleje el estado y que `openspec validate 03-ticketing-checkout --strict` siga válido. Hecho: el ADR 009 pasó a *Aceptado* (23/11/2026, alineado con este change); el ADR 011 ya estaba *Aceptado* (rev. 2, 23/11/2026, por `02-catalog-events`) y no se modificó; el ADR 010 ya estaba *Aceptado* (rev. 3) y no hay desvío que anotar porque Ticketing valida el JWT localmente (13.1).

## 13. Ajuste por ADR 010 rev. 3 y estructura de Development (tras traer `01-auth-gateway`)

- [x] 13.1 Con TDD, Ticketing ignora `X-User-*` y valida localmente el JWT ES256 de Identity contra su JWKS (caché 10 min, cooldown 30 s, stale-if-error) con `JWKSVerifier` (copia adaptada del Gateway dentro de `ticketing_app`), exigiendo `kid` y los claims `sub`, `role`, `iss=ticketera-identity`, `aud=ticketera-api`, `exp`, `iat` y `jti`; solo el rol `client` compra (`CUSTOMER` pasa a `client`); `create_app(token_verifier=...)`, tests con `TestJWTFactory`; `401 UNAUTHENTICATED`, `403 FORBIDDEN` y `503 IDENTITY_UNAVAILABLE`. Verificado con tests nuevos del verificador y de la API y la suite de Ticketing en verde.
- [x] 13.2 Se eliminan `GATEWAY_AUTH_MODE` y el ruteo propio del Gateway; Ticketing se integra en `route_table.py` (cuatro rutas de compra con `allowed_roles={"client"}`) y en `HttpxUpstreamProxy` con `TICKETING_SERVICE_URL` (plazo de 10 s). Verificado con tests del Gateway (Authorization reenviado, `X-User-*` descartado, 401/403, `/payments` y `/webhooks/gateway` no expuestos).
- [x] 13.3 Los paquetes pasan a `ticketing_app` y `payments_app` y los tests a `tests/ticketing`, `tests/payments` y `tests/shared`, con un arnés de PostgreSQL compartido; verificado: Ticketing 422 y Payments 129 en verde.
- [x] 13.4 CI: Ticketing y Payments entran al job "Run Tests" de `pr-pipeline.yml` (dependencias, `PYTHONPATH`, cobertura), a `sonar-project.properties` y a `import-linter` (cuatro contratos nuevos), y sus OpenAPI se validan. Verificado reproduciendo el job en un contenedor limpio de Python 3.12 contra PostgreSQL real: 599 passed, 8 contratos de import-linter cumplidos, 3 OpenAPI válidos.
- [x] 13.5 `alembic/env.py` de Ticketing y Payments crea el esquema del servicio si falta y confirma antes de migrar, con la tabla de versiones en ese esquema; verificado con una base vacía por servicio.
- [x] 13.6 E2E con registro y login reales en Identity (`scripts/e2e_checkout.sh`): 5 recorridos y la verificación de seguridad; p95 con JWT real: `POST /holds` 93 ms y `POST /orders` 150 ms.

## Workflow follow-up

- Revisión humana del PR (bot IA + humano) hacia `Development`; issue de GitHub vinculado (lane Code).
- Archivar con `openspec archive 03-ticketing-checkout` con la suite y Ruff en verde.
- Verificar que `openspec/specs/` contenga las cuatro capabilities fusionadas.

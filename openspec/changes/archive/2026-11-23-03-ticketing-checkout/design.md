# Design

## Context

Hoy el repo solo tiene el gateway hexagonal con `/health` (E0), PostgreSQL con los esquemas lógicos ya creados (`docker/init-db/01-init-schemas.sql`), Redis y RabbitMQ en `docker-compose.yml`. Ticketing y Payments no existen. Motivación en `proposal.md`; requisitos en `specs/ticketing-holds`, `specs/ticketing-orders-idempotency`, `specs/ticketing-checkout-saga` y `specs/payments-gateway`.

Restricciones que condicionan el diseño:

- ADR 002: PostgreSQL es la fuente de verdad de unicidad e idempotencia. **En la Etapa I no se usa Redis** en este camino.
- ADR 001: como máximo una llamada síncrona en el camino de compra (Ticketing → Payments); timeouts explícitos (5 s hacia la pasarela); *fail closed* si Payments no está.
- ADR 009: saga orquestada por Ticketing, Outbox/inbox, `UNKNOWN` ante timeout.
- ADR 011: dos mecanismos de inventario detrás de una interfaz común (`reserve`, `confirm`, `release`).
- ADR 012: crear hold p95 < 400 ms; iniciar pago p95 < 800 ms; 0 dobles ventas.
- Identity y Catalog los desarrolla otro integrante: se consumen por contrato, sin tocar su código.

## Goals / Non-Goals

**Goals:**

- Un diseño donde cada garantía de los specs viva en una restricción de PostgreSQL o en una máquina de estados del dominio, no en código de aplicación que pueda omitirse.
- Dominio puro y testeable sin infraestructura; los tests de concurrencia corren contra PostgreSQL real.
- Que el reemplazo de los adaptadores fake (identidad, catálogo) por los reales no toque dominio ni casos de uso.

**Non-Goals:**

- Validar JWT dentro de Ticketing o Payments (lo hace el Gateway; ver D2).
- El consumidor real de `catalog.event.published.v1`. Aquí solo se documenta el contrato y se siembra inventario con un adaptador fake (D3).
- Redis, sala de espera, caché, devoluciones solicitadas por el cliente (ADR 008, E3), conciliación diaria y sandbox de un proveedor real.
- Escalado multi-instancia del Circuit Breaker (estado compartido); ver Risks.

## Decisions

### D1. Estructura hexagonal por servicio

Cada servicio replica `gateway/`. El dominio usa `dataclass(frozen=True)` para value objects y no importa FastAPI, SQLAlchemy, SQLModel, httpx ni aio-pika.

```
src/backend/ticketing/
  main.py                      # composición: lifespan, DI, tareas de fondo
  Dockerfile  requirements.txt  alembic/
  app/domain/                  # Hold, SeatAllocation, ZoneHold, Order, Ticket, Refund, Identity (VO),
                               # máquinas de estado, errores de dominio (SeatUnavailable, ZoneSoldOut, StaleVersion...)
  app/application/
    ports.py                   # ABC: ver tabla
    hold_service.py  order_service.py  payment_retry_service.py  payment_events_handler.py  expiration_service.py
  app/infrastructure/
    adapters/                  # postgres/*, payments_http_client.py, circuit_breaker.py,
                               # rabbitmq_publisher.py, rabbitmq_consumer.py, identity_header.py,
                               # identity_fake.py, catalog_seed_fake.py, system_clock.py
    api/routes/  api/middlewares/   # holds, orders, health; request_id + bitácora (ADR 005)
src/backend/payments/          # misma forma: domain/ application/ infrastructure/
```

Puertos (todos `ABC` en `application/ports.py`, según AGENTS.md):

| Servicio | Puerto | Responsabilidad |
|---|---|---|
| Ticketing | `UnitOfWork` | Transacción corta; expone los repositorios y el Outbox |
| Ticketing | `InventoryStrategy` (`SeatInventory`, `ZoneInventory`) | `quote` / `reserve` / `confirm` / `release` por tipo de sección (ADR 011); cada estrategia atiende solo su parte del hold |
| Ticketing | `HoldRepository`, `OrderRepository`, `RefundRepository` | Persistencia de agregados con `version` |
| Ticketing | `IdempotencyStore` | `begin`, `complete`, `release` sobre PostgreSQL |
| Ticketing | `PaymentsClient` | `create_payment(...)`; el breaker lo decora |
| Ticketing | `IdentityPort` | Identidad del request (D2) |
| Ticketing | `Outbox`, `InboxGuard`, `Clock` | Eventos confiables, deduplicación, tiempo inyectable |
| Payments | `PaymentGatewayPort` | `charge`, `lookup(idempotency_key)`, `refund(refund_id, ...)` |
| Payments | `PaymentRepository`, `RefundRepository`, `Outbox`, `InboxGuard`, `Clock` | Igual que arriba |

**Tiempo:** todo instante (`held_until`, `locked_until`, retención, backoff, expiración) lo entrega el puerto `Clock`, nunca `now()` de la base de datos. El adaptador real (`SystemClock`) devuelve `datetime.now(UTC)` y los tests inyectan `FakeClock`. Los adaptadores PostgreSQL reciben el instante como parámetro (`:now`) y lo compara la consulta; así los tests con `FakeClock` (hold vencido, claves de 24 h, backoff) controlan el tiempo de punta a punta, incluida la base.

SQLAlchemy 2 async vive solo en `infrastructure/adapters/postgres/`, usado como **Core con SQL explícito** (`text()`), sin ORM ni modelos declarativos: los repositorios mapean a mano filas y entidades de dominio. Las excepciones de BD se traducen en el adaptador a errores de dominio (violación de `uq_seat_active` → `SeatUnavailable`), nunca se propagan al dominio.

**Alternativas descartadas:** (a) usar modelos SQLModel como entidades de dominio: ahorra mapeo, pero viola la regla de la capa y acopla las máquinas de estado al ORM; (b) ORM con mapeo declarativo entre modelos y entidades: el camino crítico depende de sentencias que el ORM oculta (índice único parcial, `UPDATE` condicional de cupo, `UPDATE ... RETURNING`, savepoints), así que se prefiere SQL explícito de Core, que además se lee igual que D5. `sqlmodel` no es dependencia del servicio.

### D2. Identidad: Ticketing valida localmente el JWT de Identity (ADR 010 rev. 3)

Identity emite el JWT ES256 (`kid`, `iss=ticketera-identity`, `aud=ticketera-api`, `sub` UUID, `role`, `exp`, `iat`, `jti`). El Gateway lo valida y aplica RBAC por ruta (defensa en profundidad); **Ticketing lo vuelve a validar localmente** contra el JWKS de Identity y **ignora por completo los headers `X-User-*`**: la identidad sale únicamente del token. Los roles son `client`, `event_owner` y `admin` (minúscula); solo `client` compra (ADR 010).

- **Verificador.** `TokenVerifierPort.verify(token) -> Identity` en `application/ports.py`; el adaptador `JWKSVerifier` (`infrastructure/adapters/jwks_verifier.py`) es una **copia adaptada** del de `gateway_app` (cada servicio tiene la suya, como `catalog_app`): exige `alg=ES256` y `kid`, valida firma, `iss`, `aud`, `exp` (leeway 30 s) y la presencia de `sub`, `role`, `iss`, `aud`, `exp`, `iat` y `jti`; el `sub` debe ser un UUID y el rol uno de los tres conocidos. El JWKS se cachea 10 min; un `kid` desconocido lo refresca a lo sumo cada 30 s; si Identity no responde y hay caché se sigue con las claves viejas (stale-if-error), y con la caché fría responde `503 IDENTITY_UNAVAILABLE` (no 401: el token no está probado inválido).
- **API.** La dependencia `purchaser(request)` (`infrastructure/api/auth.py`) lee `Authorization: Bearer`, verifica el token y exige el rol `client`: sin token o token inválido → `401 UNAUTHENTICATED`; otro rol → `403 FORBIDDEN`. La propiedad se aplica siempre en Ticketing: un hold u orden ajeno responde 404 (`HOLD_NOT_FOUND`, `ORDER_NOT_FOUND`).
- **Inyección.** `create_app(token_verifier=...)`, como `catalog_app`. En tests se usa el `JWKSVerifier` real con el JWKS de `TestJWTFactory` (sin red); no hay adaptador fake de identidad.
- **Gateway.** `route_table.py` declara las cuatro rutas de compra con `allowed_roles={"client"}` y `upstream="ticketing"`; `HttpxUpstreamProxy` resuelve `TICKETING_SERVICE_URL`, **conserva `Authorization`** (Ticketing lo valida) y descarta todo `X-User-*` del cliente. El plazo hacia Ticketing es de 10 s (el de identity sigue en 5 s) porque `POST /orders` espera la llamada a Payments (hasta 6 s). `/payments` y `/webhooks/gateway` no se exponen.
- Ticketing y Payments **no publican puertos al host** en Compose: solo son alcanzables desde la red de servicios, por el Gateway.
- **Configuración.** `IDENTITY_SERVICE_URL` (JWKS en `/.well-known/jwks.json`), `JWT_ISSUER` y `JWT_AUDIENCE`; Ticketing espera a que Identity esté sano en Compose.

**Historia.** La primera versión de este change aceptó un desvío del ADR 010 (Identity no existía): el Gateway reescribía `X-User-*` y Ticketing los leía, con un ruteo propio y un modo `GATEWAY_AUTH_MODE`. Al incorporarse `01-auth-gateway` y el ADR 010 rev. 3 se reemplazó por lo anterior: **ya no hay desvío del ADR 010**, y se eliminaron `GATEWAY_AUTH_MODE`, el ruteo propio del Gateway, `HeaderIdentityAdapter` y `FakeIdentityAdapter`.

### D3. Contratos mockeados de Identity y Catalog

**Identity** (contrato confirmado, ADR 010 rev. 3): JWT ES256 con `kid`; `sub` es el UUID del usuario y `role` es `client`, `event_owner` o `admin`. Ticketing solo consulta el JWKS de Identity (cacheado) para validar firmas; no hay llamada a Identity por solicitud en el camino de compra.

**Catalog**: Ticketing **no** llama a Catalog en el camino de compra (ADR 001 permite una sola llamada síncrona). Mantiene una proyección local (`event_sale`, `inventory_section`, `seat`, `zone_inventory`) poblada por el evento `catalog.event.published.v1`. Contrato esperado:

```json
{
  "message_id": "uuid", "type": "catalog.event.published.v1", "version": 1,
  "occurred_at": "2026-11-22T12:00:00Z", "trace_id": "uuid",
  "payload": {
    "event_id": "uuid", "owner_id": "uuid", "currency": "ARS",
    "limits": {"max_seats_per_order": 6, "max_zone_qty_per_order": 8},
    "hold_ttl_seconds": 600,
    "sections": [
      {"section_id": "uuid", "type": "NUMBERED", "price_minor": 150000,
       "seats": [{"seat_id": "uuid", "row": "A", "number": 1}]},
      {"section_id": "uuid", "type": "GENERAL", "price_minor": 80000, "capacity": 500}
    ]
  }
}
```

En este change, `catalog_seed_fake.py` carga un mensaje de ese formato en las tablas locales, para tests y desarrollo (también como script de siembra). El consumidor real lo entrega el integrante de Catalog.

### D4. Modelo de datos de Ticketing (esquema `ticketing`)

| Tabla | Claves y restricciones relevantes |
|---|---|
| `inventory_section` | `section_id`, `event_id`, `type` (`NUMBERED`/`GENERAL`), `price_minor`, `currency` |
| `seat` | `seat_id`, `section_id`, fila, número |
| `zone_inventory` | `zone_id`, `capacity`, `available`; `CHECK (available >= 0 AND available <= capacity)` |
| `hold` | `hold_id`, `user_id`, `event_id`, `status`, `held_until`, `extension_count`, `version`, `currency` (copia del precio, ver abajo) |
| `seat_allocation` | `hold_id`, `event_id`, `seat_id`, `status`, `held_until`, `unit_price_minor` (copia); índice único parcial `uq_seat_active (event_id, seat_id) WHERE status IN ('HELD','SOLD')` |
| `zone_hold` | `hold_id`, `zone_id`, `qty`, `status`, `held_until`, `unit_price_minor` (copia) |
| `orders` | `order_id`, `hold_id`, `user_id`, `status`, `total_minor`, `failure_reason` y `failure_detail` (nulos salvo en `FAILED`), `payment_id` (nulo hasta registrar el pago), `payment_attempts`, `next_payment_attempt_at`, `version` |
| `ticket` | `ticket_id`, `order_id`, `seat_id` nullable, `zone_id` nullable, `status` |
| `refund` | `refund_id` (PK), `order_id`, `payment_id`, `status` (`REQUESTED`/`COMPLETED`/`FAILED`), `reason` |
| `idempotency_key` | PK `(user_id, method, route, key)`, `request_hash`, `status`, `response_status`, `response_body`, `locked_until`, `created_at` |
| `outbox`, `inbox` | D9 |

`hold` es el agregado que ve la API y el que lleva `version`. `seat_allocation` y `zone_hold` llevan además `status` y `held_until` porque el índice parcial y la expiración por asiento los necesitan sin JOIN; se actualizan en la misma transacción que el `hold` por un único camino de guardado del agregado. El test de invariante lo verifica.

**Copia del precio en el hold.** Al crear el hold se toma una copia del precio unitario desde la proyección local de Catalog (`inventory_section.price_minor` y `currency`) y se guarda con el hold: `hold.currency` y, por cada línea, `seat_allocation.unit_price_minor` (un asiento) o `zone_hold.unit_price_minor` (una zona). La copia vive en las líneas y no en una sola columna del hold porque un mismo hold puede mezclar secciones con precios distintos. A partir de ahí, `Hold.price()` calcula el total solo desde esa copia (`Σ unit_price_minor` de los asientos `+ Σ unit_price_minor × qty` de las zonas) y `orders.total_minor` se fija con ese valor: un cambio posterior de precio en el catálogo no altera lo que el cliente ya retuvo ni lo que se cobra, y no se consulta el catálogo al crear la orden. Decisión aceptada: el precio se guarda **por línea** (y la moneda en el hold), no en una sola columna del hold. `InventoryStrategy.quote(event_id, seat_ids, zones)` devuelve los precios unitarios vigentes de la proyección de Catalog (lanza `SEAT_NOT_FOUND` o `ZONE_NOT_FOUND`) y se invoca únicamente al crear el hold; reemplaza al `price(hold)` previsto en un principio, y el total posterior lo calcula `Hold.price()` desde la copia. Las columnas son `NULL`-ables a nivel de base (los `INSERT` a mano de los tests no las informan); el repositorio siempre las escribe y falla si debe calcular un total con una línea sin precio.

**Columnas fijadas por los tests (contrato de la migración 5.1 y 6.1).** Los tests de la sección 2 siembran y consultan estas tablas con SQL directo, de modo que la migración **debe respetar** estos nombres y tipos; cualquier otra columna debe ser nullable o tener `DEFAULT`, porque los `INSERT` de los tests no la informan:

| Tabla | Columnas que usan los tests (tipo) |
|---|---|
| `hold` | `hold_id` uuid PK, `user_id` uuid, `event_id` uuid, `status` text (`HELD`/`EXPIRED`/`RELEASED`/`SOLD`), `held_until` timestamptz, `extension_count` int, `version` int |
| `seat_allocation` | `hold_id` uuid, `event_id` uuid, `seat_id` uuid, `status` text (`HELD`/`SOLD`/`EXPIRED`/`RELEASED`), `held_until` timestamptz |
| `zone_inventory` | `zone_id` uuid PK, `capacity` int, `available` int |
| `zone_hold` | `hold_id` uuid, `zone_id` uuid, `qty` int, `status` text, `held_until` timestamptz |
| `orders` | `order_id` uuid PK (los tests solo cuentan filas) |
| `idempotency_key` | `user_id` uuid, `method` text, `route` text, `key` text, `request_hash` text, `status` text (`IN_PROGRESS`/`COMPLETED`), `locked_until` timestamptz, `created_at` timestamptz; `response_status` y `response_body` nullable |

Sin claves foráneas hacia tablas que los tests no siembren: `hold.user_id` no referencia ninguna tabla (Identity es otro contexto) y `seat_allocation.hold_id` referencia a `hold`, que los tests insertan primero.

**Zona = sección general.** El `section_id` que el cliente envía en el payload de zonas (`zones[].section_id`) es el `zone_id` de `zone_inventory`: la fila se crea con el `section_id` de la sección `GENERAL` del evento. Por eso el `UPDATE` de D5 filtra por `zone_id = :section_id` y el invariante de inventario (`capacity = available + held + sold`) se verifica por `zone_id`.

### D5. Holds sin doble venta

**Asientos** (una transacción corta, `READ COMMITTED`):

1. Ordenar los `seat_id` ascendente (evita deadlocks entre holds multi-asiento).
2. **Cesión perezosa de holds vencidos.** `SELECT DISTINCT hold_id FROM seat_allocation WHERE event_id=:e AND seat_id = ANY(:ids) AND status='HELD' AND held_until < :now`, con `:now = Clock.now()` (no `now()` de la base). Cada hold encontrado se expira **completo**, no solo la fila del asiento pedido (`expire_holds`): `hold` → `EXPIRED` (`version + 1`), todas sus asignaciones → `EXPIRED`, sus filas de `zone_hold` → `EXPIRED` y el cupo de zona se restituye sumando `qty` a `available`. Es idempotente y seguro bajo concurrencia: solo actúa sobre filas todavía `HELD` (`UPDATE ... RETURNING`), de modo que dos transacciones que expiran el mismo hold restituyen el cupo una sola vez, y toma los holds ordenados por id para no provocar deadlocks.
3. `INSERT` de una fila `HELD` por asiento (en orden), con la copia del precio. Una violación de `uq_seat_active` (envuelta en un savepoint) revierte toda la transacción y el adaptador la traduce en `SeatUnavailable` → 409 `SEAT_UNAVAILABLE`. No se reintenta (ADR 002).

**Zonas:** `UPDATE zone_inventory SET available = available - :qty WHERE zone_id=:z AND available >= :qty` + `INSERT zone_hold`, en la misma transacción y con las zonas ordenadas por id. Cero filas actualizadas **no** responde `ZoneSoldOut` de inmediato: primero se ceden los holds vencidos de esa zona (`zone_hold` `HELD` con `held_until < :now`, mismo `expire_holds`) y se reintenta el decremento **una sola vez**; si aún falla → `ZoneSoldOut` → 409 `ZONE_SOLD_OUT`. Así la disponibilidad evalúa `held_until` y la corrección no depende de la frecuencia del job.

**Orden asociada.** Si el hold expirado por la ruta perezosa tenía una orden `PENDING_PAYMENT`, esa orden debe pasar a `EXPIRED` en la misma transacción, con Outbox `ticketing.order.failed.v1`. La ruta perezosa y el job de D12 comparten una única implementación de expiración (hold, líneas, cupo **y** orden con su evento); de lo contrario un `payment.succeeded` posterior encontraría una orden `PENDING_PAYMENT` con el hold `EXPIRED`, una combinación que D10 no contempla. Se implementa en la tarea 10.10, cuando existe la tabla `orders`.

`InventoryStrategy` resuelve la modalidad según el tipo de sección; el caso de uso no distingue. `confirm` pasa `HELD` → `SOLD`; `release`/expiración devuelve el cupo de zona sumando `qty` a `available`.

**Locks:** solo optimista (`version`) sobre `hold` y `orders`: `UPDATE ... WHERE id=:id AND version=:v`; cero filas → `StaleVersion` → 409 `STALE_VERSION`. Para consumidores, un `StaleVersion` se reintenta releyendo el agregado, no se responde HTTP.

**Extensión del hold:** ocurre dentro de la transacción de creación de la orden (D7), no antes, para que un 503 no la consuma. `extension_count` pasa de 0 a 1; si ya es 1 → 409 `HOLD_ALREADY_EXTENDED`.

**Alternativa descartada:** `SELECT ... FOR UPDATE SKIP LOCKED` para asientos. Queda como plan B si el índice único mostrara demasiados conflictos (ADR 002).

### D6. `Idempotency-Key` en PostgreSQL

Un *middleware/dependencia* de la capa de infraestructura envuelve las mutaciones usando el puerto `IdempotencyStore`. La clave es **obligatoria** en `POST /holds` y `POST /orders` y **opcional** en `DELETE /holds/{id}` (protegido por `If-Match`); si llega, se aplica la misma semántica:

1. `begin`: `INSERT ... ON CONFLICT DO NOTHING` con `status=IN_PROGRESS` y `locked_until = :now + 30 s` (`:now = Clock.now()`), en su **propia transacción, confirmada de inmediato** (así los paralelos la ven).
2. Si hubo conflicto, se lee la fila:
   - `request_hash` distinto → 422 `IDEMPOTENCY_KEY_REUSED`.
   - `COMPLETED` → se devuelve `response_status` y `response_body` almacenados.
   - `IN_PROGRESS` con `locked_until` vigente → 409 `IDEMPOTENCY_IN_PROGRESS` con `Retry-After` (segundos restantes, mínimo 1).
   - `IN_PROGRESS` vencido (el proceso murió) → se retoma con `UPDATE ... WHERE locked_until < :now`; solo un worker gana.
3. `complete`: se guarda la respuesta en la misma transacción del efecto de negocio.
4. `release`: ante 503 `PAYMENTS_UNAVAILABLE` (y errores 5xx) se **borra** la fila: la clave no se consume. Las respuestas 2xx y 4xx de negocio sí se almacenan.

**Implementación (tareas 6.1 a 6.5).** `PostgresIdempotencyStore` hace `begin` y `release` en su propia transacción y `complete` dentro de la transacción del efecto (el almacén de un `UnitOfWork` está ligado a su conexión), de modo que un rollback del efecto deja la clave `IN_PROGRESS` y no guarda una respuesta falsa. El orden de decisión de `begin` es: fila inexistente o retención vencida → `STARTED`; hash distinto → `REUSED` (también con el lock vencido); `COMPLETED` → `REPLAY`; `IN_PROGRESS` vigente → `IN_PROGRESS`; lock vencido → se retoma (`SELECT ... FOR UPDATE` garantiza un solo ganador). El envoltorio HTTP (`run_idempotent`) guarda como respuesta las 4xx de negocio (con el `request_id` original) y libera la clave ante 503, 5xx o una excepción inesperada; un replay lleva el header `Idempotent-Replay: true`. **En `DELETE /holds/{id}` la clave es opcional** (si llega se aplica la misma semántica, y una clave presente pero inválida es 422 `IDEMPOTENCY_KEY_REQUIRED`): `If-Match` ya protege esa operación con el lock optimista, y los tests de 2.9 la ejercitan sin clave. La spec de idempotencia refleja esta regla. La limpieza de claves de más de 24 h es `IdempotencyStore.purge_expired(now)`, invocada por `IdempotencyCleanupService.run_once()`, que el ciclo de expiración de D12 (`ExpirationService.run_once()`, tarea 10.10) debe llamar.

`request_hash` = `sha256(json_canónico + "|" + método + "|" + ruta)` en hexadecimal, donde `json_canónico = json.dumps(cuerpo, sort_keys=True, separators=(",", ":"))` (UTF-8; un cuerpo ausente se canoniza como `{}`), `método` va en mayúsculas (`POST`, `DELETE`) y `ruta` es el path de la request con los parámetros ya sustituidos y sin query (ej. `/holds`, `/holds/3f2a…`). Es el mismo valor que se guarda en la columna `route` de la clave. Los tests lo calculan igual (`canonical_request_hash` en `tests/support_ticketing.py`) para sembrar claves `IN_PROGRESS`. Retención de 24 h; una limpieza periódica borra las vencidas (mismo job que D12). Sin Redis.

### D7. Flujo de compra: orden primero, Payments después (ADR 009)

Se sigue el orden del ADR 009: Ticketing crea la orden `PENDING_PAYMENT` y recién después llama a Payments. El `order_id` (UUID generado al crear la orden) es la `Idempotency-Key` hacia Payments.

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant G as Gateway
    participant T as Ticketing
    participant DB as PostgreSQL ticketing
    participant P as Payments
    participant X as Pasarela mock
    participant MQ as RabbitMQ
    C->>G: POST /orders (JWT, Idempotency-Key K, hold_id)
    G->>T: POST /orders (Authorization: Bearer JWT, X-Request-ID)
    T->>DB: begin idempotencia K (commit)
    T->>T: Circuit Breaker permite la llamada
    T->>DB: tx leer hold HELD, crear orden PENDING_PAYMENT, extender hold, complete K con 202
    T->>P: POST /payments (Idempotency-Key = order_id) via Circuit Breaker
    P->>X: charge (timeout 5 s)
    X-->>P: aprobado
    P-->>T: 201 payment_id SUCCEEDED
    T->>DB: registrar payment_id en la orden
    T-->>G: 202 orden PENDING_PAYMENT
    G-->>C: 202
    P->>MQ: relay Outbox payments.payment.succeeded.v1
    MQ->>T: payments.payment.succeeded.v1
    T->>DB: tx inbox, hold SOLD, orden PAID, tickets, Outbox order.paid
```

Decisiones:

- **El breaker se consulta antes de persistir.** Si está abierto: 503 `PAYMENTS_UNAVAILABLE` con `Retry-After`, sin crear la orden, sin extender el hold y liberando la fila de idempotencia (la clave no se consume, D6). En semiabierto, la consulta reserva uno de los 3 permisos de prueba, que se usa en la llamada posterior.
- **Persistencia en una sola transacción corta:** orden `PENDING_PAYMENT`, extensión única del hold (D5) y `complete` de la clave con la respuesta 202. Si el hold no es del usuario, no existe o venció, se responde 404 / 409 `HOLD_EXPIRED` / 409 `HOLD_ALREADY_EXTENDED` antes de persistir.
- **La llamada a Payments va fuera de toda transacción de BD:** no se retiene una conexión durante los hasta 6 s de la llamada.
- **Si la llamada falla después de persistir** se distingue la causa. **Falla transitoria** (el breaker se abrió entre la consulta y la llamada, timeout de la llamada, error de conexión, 5xx, 408 o 429): la orden sigue en `PENDING_PAYMENT`, el fallo se cuenta en el breaker y se responde 202 con la orden; no hay compensación inmediata, la resuelve la saga. Si el pago llegó a crearse, su resultado llega por evento; si no, el reintento acotado (abajo) vuelve a pedirlo con la misma clave; si el hold vence antes, la orden pasa a `EXPIRED` (D12) y un éxito posterior entra por pago tardío (D10). **Rechazo definitivo** (Payments responde 4xx, salvo 408 y 429): reintentar con la misma clave no cambiaría el resultado, así que en una sola transacción la orden pasa a `FAILED` con `failure_reason = PAYMENTS_REJECTED` y `failure_detail` (estado HTTP y código recibido), el hold se libera con su inventario (si todavía está `HELD`) y se registra `ticketing.order.failed.v1` (`order_id`, `hold_id`, `reason`, `detail`) por Outbox. El cliente ya recibió el 202 almacenado (con la orden `PENDING_PAYMENT`) y ve el resultado en `GET /orders/{id}` o por el evento; el reintento acotado jamás la reclama porque la orden ya no está `PENDING_PAYMENT`.
- **La orden solo cambia de estado por eventos**, aunque Payments conteste `SUCCEEDED` en la respuesta síncrona. Un único camino de confirmación (D10) y la respuesta es siempre 202 `PENDING_PAYMENT`.
- Un reintento con la misma clave devuelve la respuesta 202 almacenada, sin repetir la llamada a Payments; la clave hacia Payments (`order_id`) mantiene sin doble cobro cualquier reenvío.

**Reintento acotado de `POST /payments`.** Un servicio de aplicación (`payment_retry_service`), ejecutado por una tarea de fondo de Ticketing, reenvía la creación del pago de las órdenes que cumplan **todas** estas condiciones: `status = PENDING_PAYMENT`, `payment_id` nulo, hold `HELD` con `held_until` futuro, `payment_attempts < 4` y `next_payment_attempt_at <= now()`.

- **Misma clave:** cada reintento usa `Idempotency-Key = order_id`, así Payments responde 200 con el pago existente si el intento anterior sí llegó a crearlo, sin doble cobro.
- **Cantidad y backoff:** hasta 3 reintentos después del intento inicial (`payment_attempts` cuenta el inicial). Esperas de 2 s, 4 s y 8 s con jitter de ±25 %, calculadas con `Clock` y guardadas en `next_payment_attempt_at`.
- **Circuit Breaker:** antes de cada reintento se consulta el breaker. Si está abierto, **no se llama, no se consume intento** y `next_payment_attempt_at` se reprograma al fin de la apertura. Los fallos del reintento cuentan en el breaker como cualquier llamada.
- **Transacciones y concurrencia:** cada reintento son cuatro pasos y ninguna transacción abarca la llamada a Payments.
  1. **Consulta del breaker** (sin transacción). Si está abierto, se reprograma `next_payment_attempt_at` al fin de la apertura, sin reclamar ni consumir intento.
  2. **Claim**, en una transacción corta: `SELECT ... FOR UPDATE SKIP LOCKED` sobre las órdenes elegibles, `payment_attempts = payment_attempts + 1` y `next_payment_attempt_at = :now + lease` (el lease supera el timeout de la llamada, 6 s; valor inicial 15 s), y commit. El lease evita que otra instancia reclame la misma orden mientras la llamada está en curso.
  3. **Llamada a Payments**, fuera de transacción, con `Idempotency-Key = order_id`.
  4. **Resultado**, en una segunda transacción corta con `WHERE version = :v`: si hubo éxito se guarda `payment_id`; si falló se fija `next_payment_attempt_at` con el backoff correspondiente. Si el proceso muere entre el claim y el resultado, el lease vence y la orden vuelve a ser elegible; el intento ya quedó contado y la clave de idempotencia evita el doble cobro.
- **Cortes:** el reintento termina al registrarse `payment_id`, al cambiar el estado de la orden, al vencer el hold o al agotar los intentos. En los dos últimos casos la orden sigue `PENDING_PAYMENT` hasta que la expiración (D12) la resuelva. El reintento no extiende el hold ni crea órdenes nuevas.
- Ninguna respuesta HTTP al cliente depende del reintento: la respuesta 202 ya fue entregada y almacenada.

**Implementación del reintento (tareas 10.1 a 10.4).** La orden nace con `payment_attempts = 1` y `next_payment_attempt_at = ahora + 15 s` (el lease protege la llamada inicial en vuelo); si la llamada falla de forma transitoria, el primer reintento se reprograma a 2 s ±25 % (`schedule_payment_retry`). `PaymentRetryService` (cada 1 s) sigue los cuatro pasos de abajo con `claim_payment_retries` (CTE con `FOR UPDATE OF o SKIP LOCKED` sobre `orders` JOIN `hold`: solo órdenes `PENDING_PAYMENT` sin pago, con menos de 4 intentos y hold `HELD` vigente), `defer_payment_retries` (breaker abierto), `release_payment_attempt` (el breaker se abre justo entre el claim y la llamada) y el backoff 2, 4 y 8 s ±25 % calculado con el `Clock`. `OrderRepository.save` **no** pisa `payment_attempts` ni `next_payment_attempt_at` (solo los escriben esos métodos) y apaga la planificación cuando la orden ya tiene pago o dejó de estar pendiente. El índice parcial `ix_orders_payment_retry` acelera la búsqueda.

### D8. Circuit Breaker hacia Payments

Decisión de Etapa I, sin ADR nuevo (ver Open Questions). Es un decorador de `PaymentsClient` en `infrastructure/adapters/circuit_breaker.py`, implementación propia (sin dependencia nueva) con `Clock` inyectado para tests deterministas. Todos los valores son configurables por variable de entorno.

| Parámetro | Valor |
|---|---|
| Timeout de la pasarela (ADR 001 y 009) | 5 s |
| Timeout de la llamada Ticketing → Payments | 6 s (5 s de pasarela + 1 s de margen; Payments absorbe el timeout y responde 202 `UNKNOWN`) |
| Cuenta como fallo | timeout de la llamada, error de conexión, 5xx |
| No cuenta como fallo | 2xx (incluido 202 `UNKNOWN`) y 4xx (errores del cliente) |
| Apertura | tasa de fallos ≥ 50 % en una ventana deslizante de 20 llamadas, con mínimo 10 llamadas |
| Duración del estado abierto | 30 s |
| Semiabierto | 3 llamadas de prueba; si todas tienen éxito se cierra, si alguna falla vuelve a abrir 30 s |
| Respuesta con circuito abierto | 503 `PAYMENTS_UNAVAILABLE` + `Retry-After` = segundos restantes de apertura; **fail closed** |
| Reintentos | ninguno en el camino síncrono (el reintento lo hace el cliente con la misma clave) |
| Bulkhead | `httpx.AsyncClient` dedicado con límite de 50 conexiones y semáforo equivalente |

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant T as Ticketing
    participant B as Circuit Breaker
    participant P as Payments
    C->>T: POST /orders (clave K)
    T->>B: consultar antes de persistir
    Note over B: circuito ABIERTO
    B-->>T: rechazo, sin llamar a Payments
    T->>T: liberar clave K, sin orden persistida
    T-->>C: 503 PAYMENTS_UNAVAILABLE + Retry-After
    Note over T: el hold sigue vigente y expira por TTL
    Note over B: pasan 30 s y Payments se recupera, estado SEMIABIERTO
    C->>T: POST /orders (misma clave K, mismo payload)
    T->>B: consultar antes de persistir (permiso de prueba)
    B-->>T: permitido
    T->>T: persistir orden PENDING_PAYMENT, complete K
    T->>B: create_payment
    B->>P: llamada de prueba
    P-->>B: 201
    B-->>T: éxito
    T-->>C: 202 orden PENDING_PAYMENT
```

**Implementación (tareas 9.1 a 9.4).**

- **Estados y permisos:** `CLOSED` → `OPEN` cuando la ventana deslizante (20 llamadas) tiene al menos 10 y una tasa de fallos ≥ 50 %; `OPEN` dura 30 s (`retry_after` = segundos restantes, mínimo 1); luego `HALF_OPEN` con 3 permisos de prueba: si las 3 llamadas tienen éxito cierra (con la ventana limpia) y si una falla reabre otros 30 s completos.
- **Consulta previa con reserva:** `ensure_available()` (antes de persistir la orden) no reserva nada en `CLOSED`, falla cerrado en `OPEN` y en `HALF_OPEN` **reserva** uno de los 3 permisos, que la llamada posterior consume. Una reserva que nunca se usa (p. ej. el hold venció entre la consulta y la llamada) se devuelve pasado `BREAKER_PERMIT_TTL_S` (15 s), para que el circuito no quede trabado. `create_payment` también comprueba el circuito: sin consulta previa igual falla cerrado y no llama a Payments.
- **Qué cuenta:** solo `PaymentsCallFailed` (timeout, error de conexión, 5xx, respuesta ilegible) es fallo. Un 2xx (incluido 202 `UNKNOWN`) y un 4xx (`PaymentsRejected`: Payments respondió y está sano) cuentan como éxito; cualquier otra excepción (un bug) no se registra y devuelve el permiso. Con `OrderService`, un 4xx de Payments tras persistir la orden deja la orden `PENDING_PAYMENT` igual que un fallo (202; la resuelve la saga), en vez de un 500.
- **Cliente HTTP (`PaymentsHttpClient`):** `POST {PAYMENTS_BASE_URL}/payments` con `Idempotency-Key = order_id` y `X-Request-ID` (el del request en curso o uno nuevo), `httpx.AsyncClient` dedicado (timeout 6 s, 50 conexiones) y un semáforo de 50 como bulkhead; sin reintentos en el camino síncrono.
- **Configuración:** variables `PAYMENTS_BASE_URL`, `PAYMENTS_CALL_TIMEOUT_S`, `PAYMENTS_MAX_CONNECTIONS`, `BREAKER_FAILURE_RATE`, `BREAKER_WINDOW_SIZE`, `BREAKER_MIN_CALLS`, `BREAKER_OPEN_SECONDS`, `BREAKER_HALF_OPEN_PERMITS` y `BREAKER_PERMIT_TTL_S` (valores de la tabla por defecto); un valor inválido hace fallar el arranque. El estado del breaker es por proceso (una instancia en la Etapa I).

### D9. Outbox, inbox y RabbitMQ

- **Outbox** (`outbox` en cada esquema): `id` (= `message_id`), `seq` (identidad: ordena los eventos de una misma transacción, que comparten `created_at` porque el tiempo viene del `Clock`), `aggregate_id`, `type`, `payload`, `trace_id`, `created_at`, `published_at`, `attempts`, `last_error`. Se escribe en la misma transacción que el cambio de estado. Un relay (tarea asyncio del servicio) hace polling cada 1 s con `SELECT ... FOR UPDATE SKIP LOCKED`, publica con *publisher confirms* y marca `published_at`. Garantiza *at-least-once*, sin pérdida. El relay mantiene bloqueadas las filas reclamadas durante la publicación, así dos relays en paralelo no publican el mismo evento; si la publicación falla registra el intento y el error, conserva el orden y reintenta en la corrida siguiente. Se activa, junto con las demás tareas de fondo de Ticketing, con `TICKETING_BACKGROUND_ENABLED=true` (Compose; alias heredado `OUTBOX_RELAY_ENABLED`); si RabbitMQ no está disponible reintenta la conexión cada 5 s sin tumbar el servicio. El publicador no usa `mandatory`: un evento sin colas enlazadas todavía no es un error.
- **Inbox** (`inbox`): `PRIMARY KEY (message_id, consumer)` con `message_id` y `consumer` de tipo texto y `received_at` del `Clock`, insertada en la misma transacción que el efecto: un rollback del efecto deshace también el inbox, y la reentrega vuelve a procesarse. Un `message_id` repetido no produce efecto.
- **Envelope** de todo evento: `message_id`, `type`, `version`, `occurred_at`, `trace_id` (= `X-Request-ID`), más `aggregate_id`.
- **Topología:** un exchange `topic` (`ticketera.events`), routing key igual al nombre del evento, colas *quorum* por consumidor (`ticketing.payments-events`, `payments.refund-requests`), con reintento por cola de espera (backoff exponencial con jitter, máximo 5 intentos) y DLQ con alerta (ADR 001 y 009). Detalle: la cola principal y la DLQ (`<cola>.dlq`) son *quorum*; las esperas son una cola **clásica** por intento (`<cola>.wait.1` … `.wait.4`) porque RabbitMQ 3.x no admite TTL por mensaje en colas quorum, con TTL por mensaje igual a `1 s × 2^(intento-1)` con jitter de ±25 %, y *dead-letter* de vuelta a la cola principal. El consumidor confirma (`ack`) el mensaje original solo después de procesarlo o de reenviarlo (con *publisher confirms*) a la espera o a la DLQ; la entrega n.º 5 fallida va a la DLQ con los headers `x-attempt` y `x-error` y un log de nivel `ERROR` (la alerta).
- Los importes que viajan en los eventos (por ejemplo `amount_minor` y `currency` hacia Payments, o el total en `ticketing.order.paid.v1`) salen de la orden, cuyo `total_minor` proviene de la copia del precio del hold (D4), nunca del catálogo vigente.
- Eventos de este change: `payments.payment.succeeded.v1`, `payments.payment.failed.v1`, `payments.refund.requested.v1` (publicado por Ticketing, ADR 008), `payments.refund.completed.v1`, `payments.refund.failed.v1`, `ticketing.order.paid.v1`, `ticketing.order.failed.v1`.

### D10. Resultado del pago, pago tardío, `UNKNOWN` y reembolso

Una orden puede llegar a `FAILED` por `payments.payment.failed.v1` o por un rechazo definitivo 4xx de Payments (D7, con `failure_reason = PAYMENTS_REJECTED`); en ambos casos es un estado final y un pago exitoso posterior se trata como "estado final" (solo reembolso).

El consumidor de `payments.payment.succeeded.v1` decide así (en una transacción, con inbox):

| Estado de la orden / hold | Acción |
|---|---|
| `PENDING_PAYMENT`, hold `HELD` (aun vencido, si nadie lo tomó) | hold `SOLD`, orden `PAID`, tickets, Outbox `order.paid` |
| `EXPIRED`, asiento o cupo recuperable | readquirir (INSERT con índice único / decremento atómico) → `SOLD`, orden `PAID` |
| `EXPIRED`, asiento ya vendido o zona sin cupo | orden `FAILED_LATE_PAYMENT`, fila `refund` `REQUESTED`, Outbox `payments.refund.requested.v1` con `payment_id` y `refund_id` |
| `PAID` confirmada por **este mismo** `payment_id` (redelivery) | ignorar: no se reembolsa un pago legítimo |
| Estado final (`PAID` por otro pago, `FAILED`, `FAILED_LATE_PAYMENT`) | orden y hold **sin cambios**; fila `refund` `REQUESTED` con `refund_id` determinístico (`ON CONFLICT DO NOTHING`), Outbox `payments.refund.requested.v1` con `payment_id`, y log (nivel `WARNING`) con `order_id` y `payment_id`. No se ignora ni se lanza excepción |

`refund_id = uuid5(NAMESPACE, order_id)`, de modo que una redelivery no genera un segundo reembolso (para `FAILED_LATE_PAYMENT` el `refund_id` ya existe y no se solicita otro). Estados de la orden: `PAID`, `FAILED` y `FAILED_LATE_PAYMENT` son finales; `EXPIRED` admite solo `PAID` y `FAILED_LATE_PAYMENT` (pago tardío). La decisión (`decide_on_payment_succeeded`) recibe además si el `payment_id` entrante es el que ya confirmó la orden (`payment_matches_order`) para no reembolsar el pago legítimo ante una redelivery. `payments.payment.failed.v1` → hold `RELEASED`, zona restituida, orden `FAILED`. Un `StaleVersion` entre confirmación y expiración se reintenta; gana la primera transacción y la otra relee el estado.

```mermaid
sequenceDiagram
    autonumber
    participant MQ as RabbitMQ
    participant T as Ticketing
    participant DB as PostgreSQL ticketing
    participant P as Payments
    participant X as Pasarela
    Note over T,DB: la orden pasó a EXPIRED y otro cliente compró el asiento A-1
    MQ->>T: payments.payment.succeeded.v1 (message_id M)
    T->>DB: tx inbox(M), intentar readquirir A-1
    DB-->>T: violación de uq_seat_active
    T->>DB: orden FAILED_LATE_PAYMENT, refund REQUESTED, Outbox refund.requested
    T->>MQ: relay payments.refund.requested.v1 (payment_id, refund_id)
    MQ->>P: payments.refund.requested.v1
    P->>P: tx inbox + refund (refund_id) idempotente
    P->>X: refund (clave refund_id)
    X-->>P: ok
    P->>MQ: relay payments.refund.completed.v1
    MQ->>T: payments.refund.completed.v1
    T->>DB: registrar resultado del refund, sin cambiar orden ni inventario
```

**`UNKNOWN`:** Payments responde 202 con el pago `UNKNOWN`. Ticketing deja la orden en `PENDING_PAYMENT` y responde 202. Un job de Payments (cada 10 s) consulta `PaymentGatewayPort.lookup(idempotency_key)` y lleva el pago a `SUCCEEDED` o `FAILED`, publicando el evento correspondiente. Nunca se asume el fallo ni se reenvía un cobro.

```mermaid
sequenceDiagram
    autonumber
    participant T as Ticketing
    participant P as Payments
    participant X as Pasarela mock
    participant MQ as RabbitMQ
    T->>P: POST /payments (clave = order_id)
    P->>X: charge
    Note over P,X: sin respuesta en 5 s
    P->>P: pago UNKNOWN, sin evento
    P-->>T: 202 UNKNOWN
    T->>T: orden PENDING_PAYMENT, responder 202
    loop cada 10 s
        P->>X: lookup(idempotency_key)
    end
    X-->>P: cobro registrado una sola vez
    P->>P: pago SUCCEEDED
    P->>MQ: payments.payment.succeeded.v1
    MQ->>T: orden PAID
```

**`UNKNOWN` y TTL:** mientras el pago esté `UNKNOWN` **dentro del TTL**, el hold no se libera y la orden sigue `PENDING_PAYMENT`. Vencido el TTL, el job de expiración (D12) pasa la orden a `EXPIRED` y libera el inventario; si el pago se resuelve después como éxito, entra por el camino de pago tardío (tabla anterior): readquirir o reembolsar. La resolución cada 10 s hace que esto sea excepcional.

**Implementación del consumidor (tareas 10.5 a 10.9, 10.11).** `PaymentEventsHandler` atiende `payments.payment.succeeded.v1`, `payments.payment.failed.v1`, `payments.refund.completed.v1` y `payments.refund.failed.v1` dentro de `process_event_retrying` (inbox y efecto en una transacción; un `StaleVersion` se resuelve releyendo en una transacción nueva, hasta 3 veces).

- **Lectura consistente:** se lee la orden, luego el hold y otra vez la orden; si su `version` cambió entre medio (READ COMMITTED) se lanza `StaleVersion` y se reintenta, para no decidir con una combinación orden/hold de instantes distintos (por ejemplo `PENDING_PAYMENT` con el hold ya `SOLD` por otra confirmación en paralelo).
- **Orden de escritura fijo (anti-deadlock):** hold → líneas de inventario → orden → ticket/refund/Outbox. Es el mismo orden que usa la expiración compartida (`expire_holds`: hold, líneas, orden), así que la confirmación y la expiración simultáneas se serializan sin interbloqueo.
- **Pago tardío:** si la orden está `EXPIRED` se intenta readquirir el inventario dentro de un `savepoint` (todo o nada): los asientos se **insertan como una nueva asignación `SOLD`** (se borra la `EXPIRED` del hold; el índice `uq_seat_active` decide si otro cliente lo tomó) y la zona con decremento atómico condicional y una nueva fila `SOLD`; así no se usa la transición `EXPIRED→SOLD` que la máquina de estados de asignaciones prohíbe. Si funciona: `Hold.reacquire()` (`EXPIRED→SOLD`), orden `PAID`, tickets y `order.paid`. Si no: orden `FAILED_LATE_PAYMENT`, `refund` con `refund_id` determinístico y `payments.refund.requested.v1`; no queda nada retenido.
- **Estado final (`REFUND_ONLY`):** se solicita el reembolso (una sola vez por orden: `refund.add` devuelve `False` si ya existía) y se loguea a nivel `WARNING` el `order_id` y el `payment_id`. `Order.register_payment` admite también la orden `EXPIRED` para registrar el pago tardío.
- **Resultado de reembolsos:** `refund.completed` / `failed` solo cambian el estado de la fila `refund` (idempotente); un `refund_id` desconocido se ignora con un aviso.

### D11. Payments: modelo, mock configurable y confirmaciones

Esquema `payments`: `payment` (`payment_id`, `order_id`, `amount_minor`, `currency`, `status`, `idempotency_key` único, `request_hash`, `gateway_ref`, `version`), `refund` (`refund_id` PK, `payment_id`, `status`, `reason`), `webhook_event` (`event_id` único, deduplicación), `outbox`, `inbox`. Estados de pago: `PENDING`, `SUCCEEDED`, `FAILED`, `UNKNOWN`, `REFUNDED`; transiciones `PENDING`→`SUCCEEDED`/`FAILED`/`UNKNOWN`, `UNKNOWN`→`SUCCEEDED`/`FAILED`, `SUCCEEDED`→`REFUNDED`.

`POST /payments` inserta el pago `PENDING` con `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING` y compara `request_hash` ante conflicto (→ 200 con el pago existente, o 422 `IDEMPOTENCY_KEY_REUSED`). Invoca la pasarela **fuera de la transacción** con `asyncio.wait_for(..., 5 s)`. Respuestas: 201 si el pago quedó `SUCCEEDED`, `FAILED` o `PENDING`; 202 si quedó `UNKNOWN`.

`MockPaymentGateway` (adaptador de `PaymentGatewayPort`), configurado por `MOCK_GATEWAY_BEHAVIOR` (`success`, `reject`, `timeout`, `late_confirmation`) y, para `timeout`, por `MOCK_TIMEOUT_RESOLVES_TO` (`succeeded`/`failed`) y el timeout (`GATEWAY_TIMEOUT_S`, 5 por defecto, reducido en tests). Mantiene un libro en memoria por clave de idempotencia: un segundo `charge` con la misma clave no suma un cobro (verificable en tests: "1 cobro"). En `late_confirmation`, devuelve `PENDING` y, tras `MOCK_LATE_DELAY_S`, entrega la confirmación pasando por el mismo caso de uso de webhook.

**Confirmaciones:** `POST /webhooks/gateway` verifica firma HMAC-SHA256 y marca de tiempo dentro de ±5 min (firma inválida o fuera de ventana → 401 sin efecto), deduplica por `event_id` del proveedor (`webhook_event`) y responde 200 rápido. El mock firma con el mismo secreto compartido, de modo que la verificación se ejercita también en desarrollo.

**Reembolsos:** el consumidor de `payments.refund.requested.v1` deduplica por `message_id` (inbox) y por `refund_id` (PK de `refund`, `ON CONFLICT DO NOTHING`), llama a `PaymentGatewayPort.refund` con `refund_id` como clave de idempotencia y publica `payments.refund.completed.v1` o `payments.refund.failed.v1` por Outbox. Un pago inexistente o no `SUCCEEDED` publica `refund.failed` con motivo `PAYMENT_NOT_FOUND` o `PAYMENT_NOT_SUCCEEDED`, sin llamar a la pasarela. Ni PAN ni CVV existen en ningún modelo ni log.

**Implementación (tareas 8.1 a 8.12).**

- **Firma del webhook:** `X-Signature` es el HMAC-SHA256 hexadecimal de `"<X-Timestamp>.<cuerpo exacto>"` con `GATEWAY_WEBHOOK_SECRET`; `X-Timestamp` es ISO 8601 con zona horaria y se compara contra el `Clock` (±5 min, inclusive). Una firma inválida no consume el `event_id`. El cuerpo es `{event_id, type: payment.succeeded | payment.failed, payment_ref}` con `payment_ref` = la `Idempotency-Key` del pago. Responde `200` con `processed`, `duplicate` (event_id repetido) o `ignored` (referencia desconocida o pago que ya no admite cambios: `SUCCEEDED`, `FAILED` o `REFUNDED`).
- **Un único camino de resolución:** la respuesta síncrona de la pasarela, el job de `UNKNOWN` y el webhook usan la misma función (`apply_gateway_result`), que cambia el estado y registra el evento en el Outbox en la misma transacción. El mock en `late_confirmation` entrega su confirmación firmada al mismo `WebhookService` que el endpoint HTTP.
- **Mock:** en `timeout` registra el cobro en su libro (con `MOCK_TIMEOUT_RESOLVES_TO`) y no responde; el llamador agota `GATEWAY_TIMEOUT_S` y deja el pago `UNKNOWN`. Cualquier error inesperado de la pasarela (red, excepción) también deja `UNKNOWN`: nunca se asume el fallo. La resolución usa solo `lookup`, jamás reenvía un cobro.
- **Reembolso en tres pasos (D7), sin retener una transacción durante la llamada a la pasarela:** (1) *transacción corta 1*: registrar el inbox y crear el `refund` en `PENDING` (si el pago no existe o no está `SUCCEEDED`, el `refund` se crea directamente `FAILED` con `PAYMENT_NOT_FOUND` o `PAYMENT_NOT_SUCCEEDED` y su evento, sin llamar a la pasarela) y **confirmar**; (2) llamada a `PaymentGatewayPort.refund` **fuera de transacción**, con plazo (`asyncio.wait_for`) e idempotente por `refund_id`; (3) *transacción corta 2*: guardar el resultado (`COMPLETED` o `FAILED` con motivo; pago `REFUNDED` en el éxito) y registrar `payments.refund.completed.v1` / `failed.v1` en el Outbox. La fila del `refund` se relee con `FOR UPDATE` en el paso 3, así que dos instancias no aplican el mismo resultado.
- **Retomar un refund `PENDING`:** si el proceso cae entre los pasos 1 y 3, o la pasarela falla o no responde, el `refund` queda `PENDING` (el inbox ya está confirmado, así que reentregar el mensaje no lo reprocesa). `RefundService.resume_pending()` —un job cada `REFUND_RESOLVER_INTERVAL_S` (10 s)— lo retoma pasado un tiempo de gracia (`REFUND_RESUME_AFTER_S`, 30 s, para no pisar a uno en vuelo) y repite los pasos 2 y 3 con el **mismo `refund_id`**; como la pasarela es idempotente por `refund_id`, un reembolso que la pasarela ya ejecutó pero cuya respuesta se perdió no se duplica. **Backoff con techo y alerta:** cada intento fallido suma `attempts` y programa `next_attempt_at` con backoff exponencial (`base × 2^(intento-1)`, base = `REFUND_RESUME_AFTER_S`, 30 s, y techo `REFUND_RETRY_CAP_S`, 300 s): 30, 60, 120, 240 y luego 300 s. Pasados 10 intentos cada nuevo fallo registra un log `ERROR` con el `refund_id` (la alerta), pero el refund **nunca se marca `FAILED`** por una pasarela caída: no se asume el fallo y se sigue reintentando con el mismo `refund_id`. **Un solo refund activo por pago:** un índice único parcial (`uq_refund_active` sobre `payment_id` para los refunds que no están `FAILED`) impide que dos solicitudes distintas del mismo pago, incluso en paralelo, lleguen a la pasarela; la segunda se registra directamente `FAILED` con el motivo `REFUND_ALREADY_REQUESTED` y su evento `payments.refund.failed.v1`. Los `FAILED` no cuentan para el índice. El estado inicial del `refund` de Payments es `PENDING` (no `REQUESTED`, que es el de Ticketing en D4).
- **Sin datos de tarjeta:** el cuerpo de `POST /payments` es `extra="forbid"` y el manejador de errores de validación no devuelve el cuerpo recibido, así que un PAN o CVV enviado por error se rechaza (`422 VALIDATION_ERROR`) sin llegar a la base ni a los logs; un test escanea el esquema y los logs.
- **Puertos de Payments:** `PaymentGatewayPort` (`charge`, `lookup`, `refund`), `PaymentRepository`, `RefundRepository`, `WebhookEventRepository` (`webhook_event`, no listado en la tarea 8.3), `Outbox`, `InboxGuard`, `EventPublisher`, `UnitOfWork` y `Clock`. El Outbox, el inbox, el relay y el consumidor son los mismos que los de Ticketing, replicados en cada servicio (database-per-service, sin librería compartida).
- Las tareas de fondo (relay, resolución de `UNKNOWN` cada 10 s y consumidor de `payments.refund-requests`) se activan con `PAYMENTS_BACKGROUND_ENABLED`.

### D12. Expiración y limpieza

Una tarea de fondo del servicio (cada 30 s, ADR 002) con `pg_try_advisory_xact_lock` para que solo una instancia trabaje: toma holds `HELD` con `held_until < :now` (`Clock`) en lotes (`FOR UPDATE SKIP LOCKED`), y por cada uno, en una transacción: hold y asignaciones → `EXPIRED`, `available += qty` en zonas, y la orden `PENDING_PAYMENT` asociada → `EXPIRED` con Outbox `ticketing.order.failed.v1` (motivo `EXPIRED`). **Esta misma expiración (hold, líneas, cupo, orden y evento en el Outbox) es la que ejecuta la ruta perezosa de D5**: ambas comparten una sola implementación, para que una orden nunca quede `PENDING_PAYMENT` con su hold ya `EXPIRED`. El mismo ciclo borra claves de idempotencia de más de 24 h (contadas con `Clock`). El ciclo se expone como `ExpirationService.run_once()` (también lo invoca la tarea de fondo y los tests). **Implementación (tarea 10.10):** `run_once` abre una transacción, toma `pg_try_advisory_xact_lock` (si otra instancia lo tiene, no hace nada), llama a `HoldRepository.expire_due(now, lote)` y después corre `IdempotencyCleanupService`. `expire_due` selecciona los holds vencidos con `FOR UPDATE SKIP LOCKED` y ejecuta `expire_holds`, **la misma función SQL** que usa la reserva perezosa: hold, asignaciones y zonas `EXPIRED`, cupo restituido una sola vez, orden `PENDING_PAYMENT` → `EXPIRED` y `ticketing.order.failed.v1` (motivo `EXPIRED`) por Outbox en la misma transacción. `HoldService.expire_due` delega en el mismo método. Un rechazo 4xx de Payments que llega cuando la orden ya fue expirada la deja `EXPIRED` (ya estaba resuelta). La corrección no depende de este job: la disponibilidad evalúa `held_until` (D5).

### D13. API y errores

| Servicio | Endpoint | Éxito | Errores |
|---|---|---|---|
| Ticketing | `POST /holds` | 201 | 401 `UNAUTHENTICATED`, 403 `FORBIDDEN`, 404 `SEAT_NOT_FOUND`/`ZONE_NOT_FOUND`, 409 `SEAT_UNAVAILABLE`/`ZONE_SOLD_OUT`/`IDEMPOTENCY_IN_PROGRESS`, 422 `LIMIT_EXCEEDED`/`VALIDATION_ERROR`/`IDEMPOTENCY_KEY_REQUIRED`/`IDEMPOTENCY_KEY_REUSED` |
| Ticketing | `DELETE /holds/{id}` (`If-Match: <version>`) | 200 (`RELEASED`) | 401 `UNAUTHENTICATED`, 403 `FORBIDDEN`, 404 `HOLD_NOT_FOUND`, 409 `STALE_VERSION`/`HOLD_HAS_ORDER`/`IDEMPOTENCY_IN_PROGRESS`, 422 `IF_MATCH_REQUIRED`/`IDEMPOTENCY_KEY_REQUIRED`/`IDEMPOTENCY_KEY_REUSED` (los de idempotencia solo si llega la clave) |
| Ticketing | `POST /orders` | 202 | 401 `UNAUTHENTICATED`, 403 `FORBIDDEN`, 404 `HOLD_NOT_FOUND`, 409 `HOLD_EXPIRED`/`HOLD_ALREADY_EXTENDED`, 422 `VALIDATION_ERROR`, 503 `PAYMENTS_UNAVAILABLE`, más los de idempotencia |
| Ticketing | `GET /orders/{id}` | 200 | 401 `UNAUTHENTICATED`, 403 `FORBIDDEN`, 404 `ORDER_NOT_FOUND` |
| Payments | `POST /payments` | 201 / 202 (`UNKNOWN`) o 200 (repetición) | 422 `IDEMPOTENCY_KEY_REUSED` |
| Payments | `GET /payments/{id}` | 200 | 404 `PAYMENT_NOT_FOUND` |
| Payments | `POST /webhooks/gateway` | 200 | 401 |

Códigos transversales de Ticketing (verificados contra `openapi.yaml` por un test de contrato): `UNAUTHENTICATED` (401, faltan o son inválidos `X-User-Id` / `X-User-Role`), `FORBIDDEN` (403, el rol no es `CUSTOMER`), `VALIDATION_ERROR` (422, cuerpo o parámetros inválidos, p. ej. un hold sin asientos ni zonas), `IF_MATCH_REQUIRED` (422, falta el header `If-Match` al liberar un hold) `ZONE_NOT_FOUND` (404, la zona no existe en el evento) y `HOLD_HAS_ORDER` (409, `DELETE /holds/{id}` sobre un hold que ya tiene una orden: ni el hold ni la orden cambian; el hold de una orden se libera por la saga —pago fallido, rechazo definitivo o expiración— y nunca por el cliente, porque liberarlo mientras un pago está en curso dejaría un cobro sin inventario).

Cuerpo de error uniforme: `{"code": "...", "message": "...", "request_id": "..."}`. Ambos servicios replican el middleware de `X-Request-ID` y bitácora del gateway (ADR 005) y exponen `/health`. Los contratos OpenAPI se escriben *contract-first* antes de las rutas.

### D14. Estrategia de pruebas (TDD)

- **Dominio:** pruebas unitarias puras (máquinas de estado con tabla de transiciones, `Hold`, `Order`).
- **Aplicación:** casos de uso con adaptadores fake de los puertos (identidad, reloj, `PaymentsClient`, `PaymentGatewayPort`).
- **Integración con PostgreSQL real** (obligatorio para concurrencia: SQLite no ofrece índices parciales ni el mismo aislamiento): base `ticketera_test` en el Postgres de Compose, con migraciones Alembic aplicadas. Los escenarios clave se ejecutan con `asyncio.gather`: 100 tareas sobre un asiento; 200 sobre una zona de 50; la misma clave 10 veces. Se verifican por SQL el conteo de asignaciones activas y `capacity = available + held + sold`.
- **Reintento de pago:** pruebas de aplicación con `FakeClock` y `FakePaymentsClient` guionado (backoff, misma clave, breaker abierto, corte por hold vencido).
- **Contrato:** pruebas contra el OpenAPI de cada servicio; los consumidores se prueban con los eventos de ejemplo de D3.
- **Rendimiento:** una prueba de humo que mide p95 de `POST /holds` y de `POST /orders` (con el mock en éxito, sin contar pasarela) contra las metas del ADR 012. La validación con carga real es de la Etapa III.

## Risks / Trade-offs

- [Ticketing valida el JWT contra el JWKS de Identity: si Identity cae, con la caché fría no se puede validar] → caché de 10 min con stale-if-error (con claves en caché las compras siguen), respuesta `503 IDENTITY_UNAVAILABLE` y no 401 cuando no se puede validar, y Ticketing y Payments no publican puertos en Compose.
- [Estado del Circuit Breaker por proceso: con varias instancias de Ticketing cada una tiene su propio estado] → Aceptable en la Etapa I (una instancia). Si se escala, se compartiría el estado o se aceptaría la divergencia.
- [Contención sobre la fila de `zone_inventory` bajo carga] → Mitigada por la sala de espera (E3); plan B de ADR 002: partir el contador en N sub-contadores.
- [Falla la llamada a Payments después de persistir la orden, sin que Payments registre el pago] → Reintento acotado con la misma clave (3 reintentos, backoff, respetando el breaker); si se agota, la orden queda `PENDING_PAYMENT` y expira por TTL (D12) sin cobrar nada. El cliente ve el estado por `GET /orders/{id}`.
- [Orden y pago pueden quedar desfasados por el relay (latencia ≈ 1 s) y la redelivery] → Estados intermedios visibles (`PENDING_PAYMENT`), consumidores idempotentes y reintento con backoff.
- [El mock en memoria no reproduce una pasarela real] → Suficiente para contratos y concurrencia; el sandbox real queda diferido (proposal).
- [Los holds multi-asiento pueden abortar completos por un solo asiento tomado] → Es el comportamiento especificado (409 `SEAT_UNAVAILABLE`); la UI ofrece elegir otro.
- [El pool de conexiones limita la concurrencia efectiva de las pruebas] → Pool de pruebas ajustado por debajo del `max_connections` de PostgreSQL; las 100 tareas contienden igualmente por la restricción única.
- [Desvío del ADR 010 (validación local de JWT y token de servicio)] → Documentado en D2; no se modifica el ADR dentro de este change.

## Migration Plan

1. **Esquemas y credenciales:** agregar `docker/init-db/02-service-roles.sql` que crea los roles `ticketing_svc` y `payments_svc` con permisos solo sobre su esquema (ADR 001). Los scripts de `init-db` corren solo al crear el volumen: en entornos existentes hay que recrearlo (`docker compose down -v`) o aplicar el script a mano.
2. **Migraciones:** Alembic por servicio, con tabla de versiones en su propio esquema; migraciones retrocompatibles (expand/contract, ADR 001).
3. **Compose:** agregar `ticketing` y `payments` (sin puertos publicados, con healthcheck, dependiendo de Postgres y RabbitMQ). El Gateway enruta `/holds` y `/orders` hacia Ticketing y reescribe los headers de identidad.
4. **Despliegue:** primero Payments, luego Ticketing, luego el cambio de ruteo del Gateway. Rollback: quitar las rutas del Gateway; los servicios y sus esquemas pueden permanecer sin efecto (no existen datos previos que migrar).
5. **Configuración:** `MOCK_GATEWAY_BEHAVIOR` por entorno (`success` por defecto) y los parámetros del breaker (D8) por variables de entorno.

## Open Questions

- ¿Conviene promover los parámetros del Circuit Breaker (D8) a un ADR cuando se mida en el stress test de la Etapa III? No bloquea este change.
- ¿Se revisa el ADR 010 (rev.) para reflejar que en la Etapa I los servicios confían en los headers del Gateway, o se mantiene el desvío solo en este diseño hasta que Identity esté disponible? Lo define el equipo junto con quien desarrolla Identity.
- ¿Cuándo entrega Catalog el consumidor real de `catalog.event.published.v1`? Mientras tanto se siembra inventario con el adaptador fake de D3.

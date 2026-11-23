# HANDOFF — change `03-ticketing-checkout`

Estado para retomar el trabajo sin contexto previo. **Actualizado hasta: sección 10 (Órdenes y saga en Ticketing).** Si leés esto después
de otra sección, mirá `git log` y `tasks.md`: la verdad está ahí; este archivo es el resumen.

## Dónde estamos

- Rama: `E1-feature/03-ticketing-checkout` (parte de `Development`). **Sin push y sin PR**: el PR a `Development` se abre
  recién al final, con código y tests pasando (decisión del equipo).
- Change de OpenSpec: `openspec/changes/03-ticketing-checkout/` (`proposal.md`, `design.md`, `tasks.md`, `specs/`).
  Validar siempre con `openspec validate 03-ticketing-checkout --strict`.
- Flujo: TDD estricto (test en rojo → código → verde), todo dentro de Docker, una sección por vez y **parar al terminarla
  para revisión**. `AGENTS.md` y `CLAUDE.md` están sin trackear a propósito: no tocarlos ni commitearlos.
- Commits: Conventional Commits en español, terminan con la línea `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

| Sección | Estado | Commit principal |
|---|---|---|
| 1 Andamiaje y arnés | hecha | `0c2371d` |
| 2 Tests en rojo (concurrencia, idempotencia) | hecha; **2.9 abierta hasta 10.10** | `7abe8e8` |
| 3 Dominio de Ticketing | hecha | `5f566b9` (+ `4b7928e` ajuste de spec) |
| 4 Puertos, fakes y casos de uso | hecha | `33d7c0f` (+ `4906c21` copia del precio) |
| 5 Adaptadores PostgreSQL, rutas de holds | hecha | `ea193ac` (+ `09cacd3`, `b914c92` ajustes) |
| 6 Idempotencia en PostgreSQL | hecha | `201235c` (+ `cbba03f` spec) |
| 7 Outbox, inbox y RabbitMQ | hecha | `e725489` |
| 8 Payments | hecha | `d24a4ce` (+ `d659d8e` reembolso en tres pasos, `5e205f7` backoff y un refund activo por pago) |
| 9 Circuit Breaker y cliente de Payments | hecha | `a9c21fc` |
| 10 Órdenes y saga en Ticketing | hecha | `81272e0` (+ `87775e6` HOLD_HAS_ORDER y reintento de deadlocks) |
| 11 Gateway y contratos | hecha | `7c7e473` |
| 12 Integración y cierre | 12.1 a 12.5 hechas; **12.6 (ADR 009/011) y archivado en espera** | ver `git log` (`test(e2e): …`) |

## Tests (todo vía Docker)

- Ticketing: `docker compose run --rm ticketing pytest tests/<archivo>`. Hoy: **392 passed, 0 rojos** (Payments 128, Gateway 32) (la sección 2 completa quedó en verde).
- Payments: `docker compose run --rm payments pytest tests` → 126 passed.
- Lint: `docker compose run --rm ticketing ruff check .` (config única en el `pyproject.toml` de la raíz).
- Cada servicio solo colecta sus tests (`collect_ignore_glob` en `src/backend/tests/conftest.py` según `SERVICE_NAME`);
  los de Payments se llaman `test_payments_*`. El CI del gateway (sin dependencias de los servicios) colecta solo
  `test_health.py`; se verificó reproduciéndolo con una imagen limpia.
- El código de los servicios está **dentro de la imagen** (solo `tests/` se monta): tras editar código, `docker compose build`.
  Para autocorregir lint en el host: `docker run --rm -v "$PWD":/r -w /r --entrypoint ruff <imagen> check src/backend --fix`.

## Entorno de desarrollo

`docker compose up -d` levanta postgres, redis, rabbitmq, gateway, ticketing y payments (sin puertos publicados para estos
dos). La base de desarrollo está en la última migración (`alembic upgrade head` por servicio). Las tareas de fondo se
activan por variables de Compose (`TICKETING_BACKGROUND_ENABLED` en Ticketing —relay, reintento de pagos, expiración y consumidor—,
`PAYMENTS_BACKGROUND_ENABLED` en Payments).
Cada vez que se verifica en vivo, hay que limpiar los datos de prueba y purgar las colas.

## Decisiones vigentes (todas aceptadas por el equipo)

- Hexagonal: el dominio no importa frameworks (hay un test). SQLAlchemy 2 usado como **Core con SQL explícito**, sin ORM ni `sqlmodel`.
- Todo instante sale del puerto `Clock` (nunca `now()` de la base); los tests usan `FakeClock`.
- Hold: guarda una **copia del precio por línea** (`unit_price_minor`) y la moneda; el total de la orden sale de esa copia (`Hold.price()`).
- Orden: `PAID`, `FAILED` y `FAILED_LATE_PAYMENT` son finales; `EXPIRED` admite solo `PAID` y `FAILED_LATE_PAYMENT` (pago tardío).
  Un pago exitoso sobre una orden final no cambia la orden: se decide un reembolso (`REFUND_ONLY`), salvo la redelivery del mismo `payment_id` de una orden `PAID` (`IGNORE`).
- `Idempotency-Key`: obligatoria en `POST /holds` y `POST /orders`, opcional en `DELETE /holds/{id}` (protegido por `If-Match`). Hash: `sha256(json canónico|método|ruta)`.
  Las 4xx de negocio se almacenan; 503/5xx liberan la clave.
- Eventos: `<contexto>.<entidad>.<hecho>.v<N>`; Outbox con `seq`; colas quorum + esperas clásicas por intento con backoff y DLQ; el publicador no usa `mandatory`.
- Payments: firma del webhook = HMAC-SHA256 de `<X-Timestamp>.<cuerpo>`; el refund nace `PENDING` y se resuelve en tres pasos
  (inbox+refund / pasarela idempotente por `refund_id` fuera de transacción / resultado+Outbox); un `PENDING` se retoma con el mismo `refund_id`
  con **backoff exponencial y techo de 5 min** (30, 60, 120, 240, 300 s) y log `ERROR` con el `refund_id` pasados 10 intentos, **sin marcarlo `FAILED`**.
  Hay **un solo refund no `FAILED` por pago** (índice único parcial `uq_refund_active`); un segundo queda `FAILED` con `REFUND_ALREADY_REQUESTED`.
- Rechazo 4xx de Payments tras persistir la orden (salvo 408/429, transitorios) = **definitivo**: la orden pasa a `FAILED` con `failure_reason=PAYMENTS_REJECTED`
  y `failure_detail`, el hold se libera y se publica `ticketing.order.failed.v1`; el reintento acotado nunca la reclama (solo reclama `PENDING_PAYMENT`).
  El cliente conserva el 202 almacenado y ve el resultado por `GET /orders/{id}` o por el evento.
- Circuit Breaker propio (D8) decorando `PaymentsHttpClient`: `ensure_available()` reserva un permiso de prueba en semiabierto y la llamada lo consume;
  un 2xx (incluido 202 `UNKNOWN`) y un 4xx cuentan como éxito; un 4xx de Payments tras persistir la orden deja la orden `PENDING_PAYMENT` (202).
  Parámetros por variables `BREAKER_*` (ver `src/backend/ticketing/README.md`). `app.state.payments_client` ya está cableado (se usa en 10.2).
- Outbox/inbox/relay/consumidor están replicados en cada servicio (database-per-service, sin librería compartida).

- Saga de órdenes (sección 10): `PaymentEventsHandler` + `process_event_retrying` (un `StaleVersion` se resuelve releyendo). **Orden de escritura fijo hold →
  líneas → orden** (el mismo de la expiración) para no provocar deadlocks, y **lectura consistente** orden/hold/orden. Pago tardío = readquirir
  dentro de un `savepoint` (inserta asignaciones `SOLD` nuevas) o `FAILED_LATE_PAYMENT` + reembolso. `ExpirationService` (advisory lock, lotes con
  SKIP LOCKED, limpieza de claves) y la reserva perezosa comparten `expire_holds`, que también expira la orden y publica el evento.
- `DELETE /holds/{id}` sobre un hold que ya tiene orden responde `409 HOLD_HAS_ORDER` sin cambiar nada (el hold de una orden solo lo libera la saga: pago fallido,
  rechazo definitivo o expiración). Los deadlocks (SQLSTATE 40P01) y fallas de serialización (40001) se reintentan en el momento en
  `process_event_retrying` y en `ExpirationService`; hay tests con un deadlock real y con confirmación y expiración en paralelo.
- Reintento del pago: la orden nace con un lease de 15 s; `PaymentRetryService` hace claim con `FOR UPDATE SKIP LOCKED`, llama fuera de transacción,
  backoff 2/4/8 s ±25 % y como máximo 4 intentos en total. `OrderRepository.save` nunca pisa `payment_attempts` ni `next_payment_attempt_at`.

## Pendientes y avisos para quien siga

- **Próximo:** sección 11 (el Gateway enruta `/holds` y `/orders` hacia Ticketing y reescribe los headers `X-User-*`; contratos) y sección 12
  (integración y cierre: pruebas de punta a punta, rendimiento, ADRs 009 y 011 a *Aceptado*, archivar el change).
- **CI del equipo:** el pipeline actual solo instala las dependencias del gateway y corre `pytest` en la raíz. Los tests de
  Ticketing/Payments necesitan Postgres/RabbitMQ y sus dependencias: se corren con Docker Compose. Cambiar el pipeline es decisión del
  equipo (no se tocó). Antes del PR hay que acordar cómo se ejecutan.
- Contratos con Identity y Catalog sin confirmar: Ticketing usa `FakeIdentityAdapter` / `HeaderIdentityAdapter` (headers `X-User-*`) y
  `catalog_seed_fake` (`scripts/seed_catalog.py`). Documentado en `src/backend/ticketing/README.md`.
- El gateway de la rama usa la estructura `gateway/app`; en `E1-feature/01-auth-gateway` (otro integrante) se renombró a `gateway_app`:
  habrá que reconciliarlo al integrar.

## Mapa rápido

- `src/backend/ticketing/` y `src/backend/payments/`: `main.py` (fábrica `create_app`), `app/{domain,application,infrastructure}`, `alembic/`, `openapi.yaml`, `README.md`.
- `src/backend/tests/`: tests de los tres servicios, fakes (`fakes*.py`), contratos compartidos (`contract_*.py`) y soporte (`support_*.py`).
- `docker/init-db/`: esquemas y roles por servicio. `docker-compose.yml`: servicios y variables.

## Gateway (sección 11)
- Rutas: `POST /holds`, `DELETE /holds/{uuid}`, `POST /orders`, `GET /orders/{uuid}` hacia Ticketing; `/payments` y `/webhooks/gateway` dan 404. Detalle en `src/backend/gateway/README.md` y D2.
- Identidad siempre reescrita desde el token; `Authorization`, cookies y `X-User-*` del cliente no se reenvían. Solo `CUSTOMER` compra (403 si no).
- **Autenticación provisoria:** `GATEWAY_AUTH_MODE=none` (código: rechaza todo) o `dev` (`Bearer dev:<uuid>:<ROL>`, sin validar firma, solo desarrollo, loguea WARNING al arrancar). Compose usa `none` por defecto; `dev` se activa con `GATEWAY_AUTH_MODE=dev` en `.env` (`.env.example` lo trae). Pendiente: JWT real cuando Identity entregue el contrato (ADR 010).
- Tests del Gateway: `test_gateway_*.py` (29 + contrato). CI del Gateway reproducido desde la raíz: 31 passed. `pyyaml` agregado a `gateway/requirements.txt` (el pipeline no se tocó).
- Contratos: `test_contract_routes.py`, `test_payments_contract_routes.py`, `test_gateway_contract.py`, `test_contract_events.py`, `test_payments_contract_events.py` (envelope en `envelope_contract.py`).
- Trampa de zsh: escribir `${U}:ADMIN` y no `$U:ADMIN` (`:A` es un modificador).

## Sección 12 (cierre)
- E2E: `scripts/e2e_checkout.sh` (5 recorridos con el mock en cada modo; vacía las tablas de negocio y re-siembra; al terminar restaura mock `success` y Gateway en `none`). Driver en `src/backend/e2e/checkout_flow.py`.
- Criterios de los ADR 002 y 009: `pytest -m adr_criteria` (Ticketing 5, Payments 2). Redis detenido: 21 tests de concurrencia en verde (Ticketing no usa Redis).
- p95 (README de Ticketing): holds 39-57 ms, órdenes 45-76 ms. Script: `src/backend/e2e/perf_smoke.py`.
- Asserts de relleno quitados (`USER_A`, `original`, `ORDER_PAID`, `wait_for_next_clock`).
- **NO hecho a propósito (esperando confirmar el contrato con Identity):** tarea 12.6 (ADR 009 y 011 a *Aceptado*, nota sobre el desvío del ADR 010), `openspec archive` y verificar `openspec/specs/`. No se tocó ningún ADR.
- Trampa: el pytest de cada servicio lee su `pytest.ini` (no el `pyproject.toml` de la raíz); los markers se registran ahí.

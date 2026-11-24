# Servicio Ticketing

Inventario numerado y por zonas, holds, órdenes y tickets (change `03-ticketing-checkout`). Arquitectura hexagonal
(`ticketing_app/domain`, `ticketing_app/application`, `ticketing_app/infrastructure`). Solo es alcanzable desde la red de servicios, por el Gateway.

## Contrato de identidad (D2)

El Gateway valida el JWT y propaga, reescritos desde el token, estos headers. Ticketing no valida JWT.

| Header | Valor | Si falta o es inválido |
|---|---|---|
| `X-User-Id` | UUID del usuario (el `sub` del JWT) | `401 UNAUTHENTICATED` |
| `X-User-Role` | `CUSTOMER`, `EVENT_OWNER` o `ADMIN` | `401 UNAUTHENTICATED` |
| `X-Request-ID` | Correlation-ID (se genera si falta y se devuelve) | — |

Las rutas de compra solo admiten `CUSTOMER` (`403 FORBIDDEN` con otro rol). Un hold u orden ajeno responde `404`
(`HOLD_NOT_FOUND`, `ORDER_NOT_FOUND`). En tests y desarrollo se usa `FakeIdentityAdapter` (sin headers ni JWT).
El contrato con Identity está pendiente de confirmar con quien la desarrolla; cambiarlo implica reemplazar el adaptador
`HeaderIdentityAdapter`, sin tocar dominio ni casos de uso.

## Contrato de `catalog.event.published.v1` (D3)

Ticketing mantiene una proyección local del catálogo (`inventory_section`, `seat`, `zone_inventory`). El consumidor real
lo entrega Catalog; mientras tanto el adaptador `catalog_seed_fake` carga este mismo mensaje:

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

- El `section_id` de una sección `GENERAL` es el `zone_id` de `zone_inventory` (y el `section_id` que el cliente envía en
  `zones[]`).
- `price_minor` está en unidades menores (centavos). Al crear un hold se guarda una **copia** del precio unitario y la
  moneda; el total de la orden sale de esa copia, no del catálogo vigente (D4).
- El mensaje de ejemplo está en `scripts/catalog_event_sample.json`. La siembra es idempotente.

## Comandos (todo en Docker)

```bash
docker compose up -d postgres rabbitmq
docker compose run --rm ticketing alembic upgrade head          # migraciones (esquema ticketing)
docker compose run --rm ticketing python -m scripts.seed_catalog  # siembra el evento de ejemplo
docker compose run --rm ticketing pytest tests/<archivo>         # tests (base ticketera_test)
docker compose run --rm ticketing ruff check .
```

## Órdenes, saga y tareas de fondo

- `POST /orders` (`Idempotency-Key` obligatoria; cuerpo `{hold_id}`) responde `202` con la orden `PENDING_PAYMENT` y el pago se resuelve
  por eventos; `GET /orders/{id}` devuelve la orden con sus tickets (si está `PAID`) y el motivo si falló.
- Consume `payments.payment.succeeded.v1`, `payments.payment.failed.v1`, `payments.refund.completed.v1` y `payments.refund.failed.v1`
  (cola `ticketing.payments-events`): pago a tiempo, pago tardío (readquiere o reembolsa), pago sobre una orden final (solo reembolso).
- Publica `ticketing.order.paid.v1`, `ticketing.order.failed.v1` (motivo `PAYMENT_FAILED`, `PAYMENTS_REJECTED` o `EXPIRED`) y
  `payments.refund.requested.v1`.
- Las tareas de fondo se activan con `TICKETING_BACKGROUND_ENABLED=true` (Compose): relay del Outbox (`OUTBOX_RELAY_INTERVAL_S`, 1 s),
  reintento acotado del inicio de pago (`PAYMENT_RETRY_INTERVAL_S`, 1 s), job de expiración (`EXPIRATION_INTERVAL_S`, 30 s) y el consumidor.

## Cliente de Payments y Circuit Breaker (D8)

`app.state.payments_client` es un `PaymentsHttpClient` (httpx dedicado) decorado con un Circuit Breaker propio. Con el circuito
abierto, `POST /orders` responde `503 PAYMENTS_UNAVAILABLE` con `Retry-After`, sin crear la orden ni consumir la clave. Un 2xx
(incluido `202 UNKNOWN`) y un 4xx no cuentan como fallo; sí cuentan timeouts, errores de conexión y 5xx.

| Variable | Por defecto | Efecto |
|---|---|---|
| `PAYMENTS_BASE_URL` | `http://payments:8000` | Dirección de Payments en la red de servicios |
| `PAYMENTS_CALL_TIMEOUT_S` | `6` | Timeout de la llamada (5 s de pasarela + 1 s de margen) |
| `PAYMENTS_MAX_CONNECTIONS` | `50` | Límite de conexiones y de llamadas concurrentes (bulkhead) |
| `BREAKER_FAILURE_RATE` | `0.5` | Tasa de fallos que abre el circuito |
| `BREAKER_WINDOW_SIZE` | `20` | Tamaño de la ventana deslizante de llamadas |
| `BREAKER_MIN_CALLS` | `10` | Mínimo de llamadas en la ventana antes de evaluar la tasa |
| `BREAKER_OPEN_SECONDS` | `30` | Duración del estado abierto |
| `BREAKER_HALF_OPEN_PERMITS` | `3` | Llamadas de prueba en el estado semiabierto |
| `BREAKER_PERMIT_TTL_S` | `15` | Tiempo tras el cual una reserva de permiso sin usar se devuelve |

Un valor inválido (tasa fuera de (0, 1], ventana menor que el mínimo, etc.) hace fallar el arranque. Para observarlo en vivo:
detener `payments` (`docker compose stop payments`), enviar compras hasta que el circuito abra y volver a iniciarlo.

Variables: `DATABASE_URL` (rol `ticketing_svc`, limitado al esquema `ticketing`) y `DB_POOL_SIZE` (por defecto 20).

## Verificación de extremo a extremo y rendimiento (sección 12)

```bash
scripts/e2e_checkout.sh                       # 5 recorridos por el Gateway con el mock de Payments en cada modo
docker compose run --rm ticketing pytest tests -m adr_criteria     # criterios de verificación de los ADR 002 y 009
docker compose run --rm --no-deps -v "$PWD/src/backend/e2e:/e2e" ticketing python /e2e/perf_smoke.py 200 10
```

`scripts/e2e_checkout.sh` (con `GATEWAY_AUTH_MODE=dev`, solo para la prueba) deja la orden en el estado esperado:
`success` → `PAID` con tickets; `reject` → `FAILED` y el asiento queda libre; `timeout` (el cobro tuvo éxito) → `PAID`
tras la consulta de Payments; `late_confirmation` → `PAID` por el webhook; `timeout` (el cobro falló) → `FAILED`.
No cubre un pago que llega después de vencer el hold: eso lo cubren `test_payment_events*.py`.

**p95 medido** (stack de Compose en una notebook de desarrollo, por el Gateway, 200 solicitudes, 10 hilos, usuarios
distintos, mock de Payments en `success`; dos corridas el 2026-11-23):

| Operación | Meta (ADR 012) | Corrida 1 | Corrida 2 |
|---|---|---|---|
| `POST /holds` (1 entrada de zona) | p95 < 400 ms | 57 ms | 39 ms |
| `POST /orders` (incluye la llamada a Payments) | p95 < 800 ms | 45 ms | 76 ms |

Es una prueba de humo: la validación con carga real es de la Etapa III.

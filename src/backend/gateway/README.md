# Gateway (punto único de entrada)

Autentica, aplica el RBAC de borde y **rutea las rutas de compra hacia Ticketing** (D2, D13, ADR 010). Es el único
servicio publicado en el host (`:8000`); Ticketing y Payments solo se alcanzan por la red interna de Compose.

## Rutas expuestas

| Método y ruta | Destino | Rol requerido |
|---|---|---|
| `POST /holds` | Ticketing `POST /holds` | `CUSTOMER` |
| `DELETE /holds/{hold_id}` | Ticketing `DELETE /holds/{hold_id}` | `CUSTOMER` |
| `POST /orders` | Ticketing `POST /orders` | `CUSTOMER` |
| `GET /orders/{order_id}` | Ticketing `GET /orders/{order_id}` | `CUSTOMER` |
| `GET /health` | propia (sin autenticación) | — |

`/payments` y `/webhooks/gateway` de Payments **no** se exponen (404). Cualquier otra ruta o un id que no sea UUID: 404.

## Contrato de headers internos

El Gateway es el único control de autenticación: Ticketing confía en `X-User-Id` / `X-User-Role`.

**Hacia Ticketing** se envía exactamente:

| Header | Origen |
|---|---|
| `X-User-Id` | `sub` de la credencial (UUID). **Siempre** reescrito; el que mande el cliente se descarta. |
| `X-User-Role` | rol de la credencial (`CUSTOMER`, `EVENT_OWNER`, `ADMIN`). Siempre reescrito. |
| `X-Request-ID` | el del cliente si lo manda; si no, uno generado (UUID). Es el `trace_id` de los eventos. |
| `Idempotency-Key`, `If-Match`, `Content-Type` | los del cliente, tal cual. |

Todo otro header del cliente (`Authorization`, cookies, `X-User-*` en cualquier capitalización, headers propios) **no**
se reenvía. **Al cliente** vuelven el estado y el cuerpo de Ticketing sin alterar, más `Content-Type`, `Retry-After`,
`Idempotent-Replay` y `X-Request-ID`.

## Errores del propio Gateway

Mismo envelope que los servicios: `{"code", "message", "request_id"}`.

| HTTP | `code` | Cuándo |
|---|---|---|
| 401 | `UNAUTHENTICATED` | falta o es inválida la credencial (también con la autenticación deshabilitada) |
| 403 | `FORBIDDEN` | el rol no es `CUSTOMER` |
| 503 | `UPSTREAM_UNAVAILABLE` | Ticketing no está disponible |
| 504 | `UPSTREAM_TIMEOUT` | Ticketing no respondió en 10 s |

El Gateway no reintenta: el reintento seguro lo hace el cliente con la misma `Idempotency-Key`.

## Autenticación (variable `GATEWAY_AUTH_MODE`)

La validación del JWT la entrega Identity (contrato pendiente, ADR 010). Mientras tanto:

| Valor | Comportamiento |
|---|---|
| `none` (por defecto, también en `docker-compose.yml`) | rechaza todo con 401: **falla cerrado** |
| `dev` | acepta `Authorization: Bearer dev:<uuid>:<ROL>` **sin validar firma**: cualquiera que arme ese token entra con el rol que quiera. |

> **`dev` es solo para desarrollo local.** No se activa solo: hay que definir `GATEWAY_AUTH_MODE=dev` en `.env` (el
> `.env.example` ya lo trae: `cp .env.example .env`) y el Gateway deja un `WARNING` al arrancar. Nunca en un entorno expuesto.

Otro valor impide arrancar. `TICKETING_URL` (por defecto `http://ticketing:8000`) es el destino.

## Verificación con `curl` (todo en Docker)

```bash
cp -n .env.example .env                                              # activa GATEWAY_AUTH_MODE=dev (solo desarrollo)
docker compose up -d --build postgres rabbitmq redis payments ticketing gateway
docker compose run --rm ticketing alembic upgrade head
docker compose run --rm ticketing python -m scripts.seed_catalog      # evento 11111111-1111-4111-8111-111111111111

U=11111111-1111-1111-1111-111111111111
AUTH="Authorization: Bearer dev:${U}:CUSTOMER"

curl -si localhost:8000/holds -X POST -H "$AUTH" -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' \
  -d '{"event_id":"11111111-1111-4111-8111-111111111111","seat_ids":["a0000000-0000-4000-8000-000000000001"]}'   # 201: hold_id, version
curl -si localhost:8000/orders -X POST -H "$AUTH" -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' \
  -d '{"hold_id":"<hold_id>"}'                                                        # 202 PENDING_PAYMENT
curl -s  localhost:8000/orders/<order_id> -H "$AUTH"                                   # PAID con sus tickets

curl -si localhost:8000/holds -X POST                                                  # 401 UNAUTHENTICATED
curl -si localhost:8000/holds -X POST -H "Authorization: Bearer dev:${U}:ADMIN"          # 403 FORBIDDEN
curl -si localhost:8000/payments -X POST -H "$AUTH"                                    # 404: ruta interna
```

La identidad no se puede falsificar: un `X-User-Id: <otro>` enviado por el cliente se descarta y Ticketing ve el del token
(lo cubre `test_gateway_proxy.py`).

## Tests

```bash
docker compose run --rm -v "$PWD:/repo" -w /repo gateway pytest   # CI del Gateway: solo los test_gateway_* y test_health
```

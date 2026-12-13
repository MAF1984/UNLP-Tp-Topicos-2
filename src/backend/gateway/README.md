# API Gateway (`gateway_app`)

Punto único de entrada HTTP de la plataforma de Ticketera Virtual.

## Cómo registrar nuevas rutas y upstreams (ej. `02-catalog-events`)

El Gateway utiliza **denegación por defecto** y enrutamiento declarativo. Para exponer un nuevo microservicio **no hace falta editar el middleware**:

1. **Agregar las filas en `gateway_app/infrastructure/route_table.py`**:
   ```python
   RoutePolicy(method="GET", template="/events", public=True, upstream="catalog"),
   RoutePolicy(
       method="POST",
       template="/events",
       public=False,
       allowed_roles=frozenset({"admin", "event_owner"}),
       upstream="catalog",
   ),
   ```
2. **Registrar la URL del upstream en `HttpxUpstreamProxy`** (`gateway_app/infrastructure/adapters/identity_proxy.py`) y en `docker-compose.yml` / `.env.example` (por ejemplo `CATALOG_SERVICE_URL=http://catalog:8002`).
3. **Reutilizar el helper de tokens en tests**: importar `TestJWTFactory` desde `src/backend/tests/shared/jwt_factory.py` para mintear JWTs ES256 válidos o inválidos sin levantar Identity.

## Rutas de compra hacia Ticketing (`03-ticketing-checkout`)

| Ruta | Rol permitido | Destino |
|---|---|---|
| `POST /holds` | `client` | `ticketing` (`TICKETING_SERVICE_URL`, por defecto `http://ticketing:8000`) |
| `DELETE /holds/{hold_id}` | `client` | `ticketing` |
| `POST /orders` | `client` | `ticketing` |
| `GET /orders` | `client` | `ticketing` |
| `GET /orders/{order_id}` | `client` | `ticketing` |
| `GET /events/{event_id}/availability` | Pública | `ticketing` |

## Rutas hacia Recommendation (`08-recommendations-service`, ADR 007 rev. 2)

| Ruta | Rol permitido | Destino |
|---|---|---|
| `GET /recommendations` | Pública (JWT opcional reenviado) | `recommendation` (`RECOMMENDATION_SERVICE_URL`, por defecto `http://recommendation:8003`) |
| `GET /recommendations/preferences` | Cualquier rol autenticado | `recommendation` |
| `PATCH /recommendations/preferences` | Cualquier rol autenticado | `recommendation` |
| `DELETE /recommendations/preferences/history` | Cualquier rol autenticado | `recommendation` |

- Timeout dedicado para `recommendation`: **`3.5 s`** (`RECOMMENDATION_TIMEOUT_S`).

## Conexiones hacia los upstreams (`15-gateway-connection-pool`)

El Gateway mantiene **un cliente HTTP persistente por upstream** (identity, ticketing, catalog, recommendation, waiting-room), con pool de
conexiones y *keep-alive*; se crea en la primera solicitud a ese upstream y se cierra al apagar el Gateway. Antes se creaba un cliente y una
conexión TCP por solicitud, lo que subía el p95 de `POST /holds` a ~2 s con 1.000 usuarios concurrentes (issue #30).

| Variable | Por defecto | Efecto |
| :--- | :-: | :--- |
| `GATEWAY_POOL_MAX_CONNECTIONS` | `200` | Conexiones simultáneas por upstream; si se agotan, la solicitud espera y puede dar `504 UPSTREAM_TIMEOUT` |
| `GATEWAY_POOL_MAX_KEEPALIVE` | `100` | Conexiones inactivas que se conservan abiertas por upstream |
| `GATEWAY_POOL_KEEPALIVE_EXPIRY_S` | `4.0` | Segundos de inactividad tras los que se descarta la conexión; debe ser menor que el `timeout_keep_alive` de uvicorn en los upstreams (5 s) |

Los plazos por upstream (5 s; 10 s `ticketing`; `RECOMMENDATION_TIMEOUT_S` en `recommendation`) y el mapeo a `503 UPSTREAM_UNAVAILABLE` /
`504 UPSTREAM_TIMEOUT` no cambian.
- **Observabilidad (ADR 013):** el Gateway expone sus métricas Prometheus exclusivamente en el puerto interno **`:9100/metrics`** (`METRICS_SERVER_ENABLED=true`); cualquier `GET /metrics` en el puerto público `:8000` devuelve `404`.

- Solo el rol `client` compra: `admin` y `event_owner` reciben `403 FORBIDDEN_ROLE` en el Gateway y la solicitud no llega a Ticketing.
- **El Gateway reenvía `Authorization`**: Ticketing vuelve a validar el JWT contra el JWKS de Identity (defensa en profundidad,
  ADR 010 rev. 3) e ignora `X-User-*`; el Gateway descarta cualquier `X-User-*` que mande el cliente y agrega `X-Request-ID`
  y `traceparent`. `Idempotency-Key` e `If-Match` pasan tal cual.
- El plazo hacia Ticketing es de **10 s** (hacia Identity sigue en 5 s): `POST /orders` espera la llamada de Ticketing a
  Payments (hasta 6 s) y con 5 s el Gateway devolvería 504 con la orden ya creada.
- `/payments` y `/webhooks/gateway` son internos de Payments y **no están en la tabla**: dan 404.
- Los errores del propio Gateway usan su envelope `{"error": {"code", "message", "request_id"}}`; los de Ticketing, el
  suyo `{"code", "message", "request_id"}` (ver `docs/api/ticketing.openapi.yaml`).

Verificación de punta a punta (registro y login reales en Identity, compra por el Gateway): `scripts/e2e_checkout.sh`.

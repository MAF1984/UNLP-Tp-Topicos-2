# Design — 04-web

## Context

El motivo y el alcance están en `proposal.md`. Estado de partida, verificado en `Development`:

- `src/frontend/` solo tiene `requirements.txt`; no hay app, Dockerfile ni servicio `web` en Compose.
- El Gateway publica en `route_table.py` todo lo que la web consume: `/auth/*`, `/events*`, `/holds`, `/orders`. Las rutas de compra son solo `client`; `/payments` y `/webhooks/gateway` no se exponen.
- **Dos formatos de error**: Identity, Catalog y el propio Gateway devuelven `{"error": {code, message, request_id}}`; Ticketing devuelve `{code, message, request_id}` plano.
- El refresh token es rotativo y de un solo uso; reutilizarlo revoca toda la familia (ADR 010). El access token dura 15 minutos (`expires_in: 900`).
- El Gateway no configura CORS. No hace falta: el navegador no lo llama.
- El Gateway propaga el `X-Request-ID` recibido (`sanitize_outbound_headers`) y lo registra en su bitácora.
- Los tests del backend viven en `src/backend/tests` y `pyproject.toml` fija `testpaths` y `pythonpath` solo para el backend. `sonar-project.properties` ya incluye `src/frontend` en `sonar.sources` pero no tiene `sonar.tests` ni exclusión de tests.
- ADR vigentes que condicionan a la web: 002 (`Idempotency-Key` UUID v4 generado por la UI por intención y reutilizado en reintentos; 409 `SEAT_UNAVAILABLE` significa "elegí otro", no "reintentá"), 004 (el camino de compra no se cachea; `no-store`), 005 (`X-Request-ID` y bitácora estructurada), 009 (sin datos de tarjeta en la web), 010 (RBAC con denegación por defecto) y 011 (límites por orden: 6 asientos y 8 entradas de zona, supuestos).

## Goals / Non-Goals

**Goals:**
- Demostrar de punta a punta lo construido en E1 con el menor código posible y sin tocar el backend.
- Que cada degradación por un hueco del backend sea explícita, testeable y quede en el backlog (sección final).
- Tests rápidos de los flujos principales con el Gateway sustituido por un fake que implementa el puerto.

**Non-Goals:**
- No es el frontend final ni define su arquitectura (eso es E3, con su ADR).
- Sin diseño visual propio: solo Pico.css.
- Sin admin, sin edición ni cancelación de eventos, sin devoluciones, sin búsqueda, sin sala de espera.
- Sin escalado horizontal de la web: un proceso, varios hilos.

## Decisions

### 1. BFF síncrono con Flask; el navegador nunca ve un token

Flask atiende HTML y fragmentos HTMX; llama al Gateway desde el servidor con `httpx` síncrono. Se descarta hablar desde el navegador con el Gateway (habría que configurar CORS, guardar el JWT en el navegador y duplicar la lógica de errores en JavaScript). Flask es síncrono: no se aplica la regla "async de punta a punta" del backend, pensada para FastAPI.

### 2. Estructura y puerto del Gateway

```
src/frontend/
  web_app/
    __init__.py            create_app()
    config.py              lectura de entorno (WEB_SECRET_KEY obligatoria)
    ports.py               GatewayPort (ABC): login, refresh, register, me, logout,
                           list_events, get_event, list_seats, list_my_events, create_event,
                           add_section, publish_event, create_hold, release_hold,
                           create_order, get_order
    errors.py              ApiError + normalize_error() + catálogo código -> mensaje
    gateway_client.py      HttpxGatewayClient (adaptador del puerto)
    session_store.py       acceso tipado a la sesión + TokenRefresher con lock por sesión
    observability.py       X-Request-ID, bitácora JSON, no-store
    blueprints/            auth.py, events.py, purchase.py, owner.py, health.py
    templates/             base.html (Pico + HTMX), páginas y fragmentos
  tests/                   pytest con FakeGateway
  Dockerfile
```

`GatewayPort` es un `ABC` (misma convención que los servicios) y los tests inyectan `FakeGateway`, sin parchear internals. La web **no replica la arquitectura hexagonal completa**: no tiene dominio propio que proteger. Solo se aplica el puerto del Gateway y el aislamiento de paquetes con `import-linter`. Este desvío es consciente y queda registrado aquí.

### 3. Sesión de servidor: filesystem, un proceso, hilos

- Flask-Session con almacenamiento en filesystem (volumen `web_sessions` de Compose). Se descartó Redis: ya está en Compose, pero el ADR 004 pide una instancia separada por uso y sumarla o compartirla no se justifica para una demo; el filesystem evita configurar otra dependencia.
- Cookie `HttpOnly`, `SameSite=Lax`, `Secure` configurable (desactivado en local por HTTP). Datos en sesión: `access_token`, `refresh_token`, `access_expires_at`, `role`, `email`, `active_hold`, `orders`.
- **Gunicorn con 1 worker y varios hilos** (`gthread`). El lock por sesión es un `threading.Lock` en memoria, válido solo dentro de un proceso. Con más workers el lock no serializaría. Queda anotado como límite (ver Riesgos).

### 4. Renovación del access token con lock por sesión

Se renueva de forma proactiva: antes de cada llamada autenticada, si faltan menos de 30 segundos para `access_expires_at`. Dentro del lock de esa sesión se **relee la sesión** y se vuelve a evaluar; si otro hilo ya renovó, se usa el token nuevo.

```mermaid
sequenceDiagram
    participant B as Navegador
    participant W as Flask (hilo A y B)
    participant L as Lock de sesion
    participant G as Gateway

    B->>W: request 1 (token por vencer)
    B->>W: request 2 (token por vencer)
    W->>L: A adquiere el lock
    W->>L: B espera
    W->>G: POST /auth/refresh (refresh_token)
    G-->>W: 200 nuevo par de tokens
    W->>W: guarda tokens en la sesion
    W->>L: A libera
    W->>L: B adquiere, relee la sesion
    Note over W: token vigente: B no llama a refresh
    W->>G: GET/POST con Authorization nuevo (A y B)
```

Si `POST /auth/refresh` responde 401, se destruye la sesión y se redirige al login. No hay reintento reactivo ante un 401 de otra llamada: una mutación no se reintenta a ciegas. Se descarta renovar solo al recibir 401 (obliga a reintentar la petición, riesgoso en POST).

**Timeouts.** El Gateway aplica 5 s por defecto a sus upstreams y responde 504 `UPSTREAM_TIMEOUT`. La web usa un timeout propio mayor (`GATEWAY_TIMEOUT_S`, por defecto 10 s) para recibir ese 504 normalizado en lugar de cortar antes. `Authorization` se reenvía en las rutas públicas: el Gateway no valida el token ahí pero lo transmite, y Catalog lo usa como autenticación opcional.

### 5. Normalizador de errores y mensajes

`normalize_error(status, headers, body, request_id)` devuelve `ApiError(status, code, message, request_id, retry_after)`:

1. Si el JSON tiene la clave `error` (objeto) → toma `code`, `message`, `request_id` de ahí.
2. Si el JSON tiene `code` a nivel raíz → formato plano de Ticketing.
3. Si el JSON tiene `detail` (validación de FastAPI sin el wrapper) → `VALIDATION_ERROR`.
4. Otro cuerpo (HTML, vacío) → `UNEXPECTED_RESPONSE`, conservando el estado.
5. `httpx.TimeoutException` → 504 `UPSTREAM_TIMEOUT`; `httpx.HTTPError` → 503 `UPSTREAM_UNAVAILABLE`.

`Retry-After` se lee del encabezado si existe. El catálogo de mensajes en español cubre, como mínimo: `UNAUTHENTICATED`, `FORBIDDEN`, `INVALID_CREDENTIALS`, `EMAIL_ALREADY_EXISTS`, `SEAT_UNAVAILABLE`, `ZONE_SOLD_OUT`, `LIMIT_EXCEEDED`, `HOLD_EXPIRED`, `HOLD_NOT_FOUND`, `STALE_VERSION`, `HOLD_HAS_ORDER`, `IDEMPOTENCY_IN_PROGRESS`, `IDEMPOTENCY_KEY_REUSED`, `PAYMENTS_UNAVAILABLE`, `SECTION_ALREADY_EXISTS`, `UPSTREAM_UNAVAILABLE`, `UPSTREAM_TIMEOUT`. Un código desconocido muestra el `message` original más el `request_id`.

### 6. Idempotency-Key en campo oculto

Al renderizar el formulario de selección y el de confirmación se genera un UUID v4 y se pone en `<input type="hidden" name="idempotency_key">`. El POST usa ese valor como `Idempotency-Key`, de modo que doble clic y reenvío del navegador reutilizan la clave (y Ticketing devuelve la respuesta almacenada). Ante un **error de negocio** (409 de inventario, 422) la plantilla se vuelve a renderizar con una clave nueva, porque es una intención distinta. Ante `IDEMPOTENCY_IN_PROGRESS` se conserva la clave. El servidor valida que sea un UUID; si falta o es inválido, genera una nueva y no llama con la ausente (el backend respondería 422 `IDEMPOTENCY_KEY_REQUIRED`).

### 7. Flujo de compra y degradaciones

```mermaid
sequenceDiagram
    participant B as Navegador (HTMX)
    participant W as Flask
    participant G as Gateway
    participant T as Ticketing
    participant P as Payments (mock)

    B->>W: GET /events/{id}
    W->>G: GET /events/{id} y GET .../sections/{sid}/seats
    G-->>W: evento, secciones, asientos (sin ocupacion)
    W-->>B: seleccion (clave oculta K1)
    B->>W: POST /events/{id}/hold (K1, seat_ids, zonas)
    W->>G: POST /holds (Idempotency-Key K1)
    G->>T: crear hold
    alt asiento o zona ocupados
        T-->>W: 409 SEAT_UNAVAILABLE o ZONE_SOLD_OUT
        W-->>B: seleccion con mensaje claro y clave K2 nueva
    else ok
        T-->>W: 201 hold_id, version, held_until
        W->>W: guarda active_hold con etiquetas en la sesion
        W-->>B: pagina del hold (cuenta regresiva, clave oculta K3)
    end
    B->>W: POST /hold/confirm (K3)
    W->>G: POST /orders (hold_id, Idempotency-Key K3)
    G->>T: crear orden y pagar
    T->>P: POST /payments
    T-->>W: 202 order_id PENDING_PAYMENT
    W->>W: guarda la orden en la sesion
    W-->>B: pagina de la orden con hx-trigger every 2s
    loop hasta estado final o tiempo maximo
        B->>W: GET /orders/{id}/status (fragmento)
        W->>G: GET /orders/{id}
        G-->>W: PENDING_PAYMENT o PAID o FAILED
        W-->>B: fragmento; al ser final se omite el trigger
    end
```

- **Sin ocupación (hueco 1).** `GET .../seats` devuelve el layout sin estado. La web lo dibuja como grilla de checkboxes y se entera de la ocupación al retener; el 409 se muestra en español y la selección se conserva. Las zonas muestran capacidad, no disponibilidad.
- **Etiquetas de asiento.** Al crear el hold la web ya tiene el layout de las secciones numeradas del evento (lo necesitó para dibujar el mapa); arma un mapa `seat_id → "<sección>, fila X, asiento N"` y `zone_id → nombre de la zona` y lo guarda en `active_hold.labels`. No hace falta otra llamada a Catalog al mostrar tickets. El valor es solo de presentación: los identificadores que se envían siguen siendo los ids reales.
- **Hold activo en la sesión (hueco: no hay lectura del hold).** Solo hay un hold activo por sesión; crear otro mientras hay uno vigente lo pide liberar primero. Si la sesión se pierde, el hold queda en el backend y expira por TTL (10 min).
- **Extensión del hold.** No hay endpoint: ocurre dentro de `POST /orders` (+3 min, una vez). La cuenta regresiva usa `held_until` del hold; el servidor es la autoridad (`409 HOLD_EXPIRED`).
- **Cuenta regresiva.** `<time>` con `data-until` y un script inline de pocas líneas que actualiza el texto cada segundo. No usa CSS propio. Se descartó que HTMX consulte cada segundo por ser ruido innecesario.
- **Poll del pago.** `hx-get` con `hx-trigger="every 2s"`; el fragmento de un estado final no incluye el trigger, con lo que HTMX deja de consultar. Tiempo máximo de seguimiento: 60 s contados desde que se creó la orden (guardado en la sesión); pasado ese tiempo el fragmento ofrece un botón "Actualizar".
- **Mock de pago.** La web no lee `MOCK_GATEWAY_BEHAVIOR`: muestra lo que devuelve el backend. El README del frontend documenta qué verá el usuario con cada modo.

| `MOCK_GATEWAY_BEHAVIOR` | Lo que se observa en la web |
|---|---|
| `success` | `PENDING_PAYMENT` brevemente y luego `PAID` con tickets |
| `reject` | `FAILED` con motivo, hold liberado |
| `timeout` | `PENDING_PAYMENT` hasta que Payments resuelve el estado desconocido (`MOCK_TIMEOUT_RESOLVES_TO` = `succeeded` o `failed`) |
| `late_confirmation` | `PENDING_PAYMENT` unos segundos (`MOCK_LATE_DELAY_S`, 2 por defecto) y luego `PAID` |

Los valores salen de `payments_app/infrastructure/settings.py` (`BEHAVIORS = success, reject, timeout, late_confirmation`). `FAILED_LATE_PAYMENT` y `EXPIRED` no salen de un modo del mock por sí solos: requieren que el hold venza antes de resolverse el pago (por ejemplo, `timeout` o `late_confirmation` con una demora mayor que el TTL del hold).

### 8. "Mis tickets" desde la sesión (hueco 2)

`session["orders"]` guarda, por orden creada, `{order_id, event_id, event_title, created_at, labels}`. La página "Mis tickets" consulta `GET /orders/{id}` de cada una, con un máximo de 20 órdenes recientes, y muestra las `PAID`. Se pierde al cerrar la sesión; la página lo explica. Es una degradación consciente hasta que exista un endpoint de listado.

### 9. Panel de owner

- Fechas: el `datetime-local` se interpreta como UTC y el formulario lo rotula "(UTC)". Evita decidir zona horaria en una demo.
- Participantes: un texto por línea con formato `nombre:rol`.
- Filas de una sección numerada: un texto por línea `fila:cantidad`, por ejemplo `A:10`. Un formato inválido se rechaza en la web sin llamar al Gateway.
- Precio: se ingresa en unidades de moneda y se convierte a `price_cents` con `Decimal` (sin `float`).
- El detalle de un evento propio en `DRAFT` se pide con `Authorization` (el Gateway lo permite a owner/admin en la ruta pública con autenticación opcional).

### 10. Observabilidad y caché

- `before_request` genera o acepta un `X-Request-ID` (acepta el recibido si cumple `^[A-Za-z0-9._-]{1,64}$`, la misma regla del Gateway; si no, genera un UUID), lo guarda en `g` y se envía en cada llamada al Gateway. `after_request` lo devuelve, agrega `Cache-Control: no-store` a las respuestas dinámicas y escribe **una línea JSON** a stdout (`request_id`, `method`, `route`, `status`, `duration_ms`, `user_role`). Nunca se registran cuerpos, tokens, cookies ni contraseñas. No hay `auth_ms` ni trazas OpenTelemetry (fuera de alcance).
- Los recursos estáticos son solo los de CDN: **Pico.css y HTMX con versión exacta fijada** (sin `latest` ni rangos) y atributo `integrity` (SRI) con `crossorigin`; los hashes se calculan al implementar y se verifican en el navegador. Las páginas dinámicas van con `no-store` (ADR 004).

### 11. Seguridad acotada a una demo

- Sin JWT en el navegador, cookie `HttpOnly` + `SameSite=Lax`. No se implementa token CSRF: `SameSite=Lax` bloquea el envío de la cookie en POST entre sitios, que es el vector de CSRF clásico. Se registra como backlog E3 (token CSRF con HTMX).
- El HTML se genera con autoescape de Jinja; los datos del usuario (título, descripción) nunca se marcan `|safe`.
- Redirecciones posteriores al login solo hacia rutas internas (parámetro `next` validado como ruta relativa).
- Sin datos de tarjeta (ADR 009): la web no tiene formularios de pago.

### 12. Infraestructura, calidad y CI

- **Dockerfile** `src/frontend/Dockerfile` (Python 3.12 slim, `curl` para el healthcheck, gunicorn `--workers 1 --threads 8`).
- **Compose**: servicio `web` con `GATEWAY_URL=http://gateway:8000`, `WEB_SECRET_KEY`, `WEB_PORT` (por defecto 8080, el 8000 es del Gateway), `depends_on: gateway (service_healthy)`, volumen `web_sessions` y healthcheck sobre `GET /health`. Se monta `./src/frontend/tests` como en los demás servicios.
- **Tests**: en `src/frontend/tests`, sin `__init__.py` y con `--import-mode=importlib`, para no chocar con el paquete `tests` del backend; se ejecutan en una invocación **separada** de pytest. Se agrega `src/frontend` al `pythonpath` de `pyproject.toml` y `web_app` a `known-first-party` de Ruff.
- **import-linter**: `web_app` entra en el contrato `independence` junto a los servicios, y un contrato `forbidden` impide que `web_app` importe cualquier paquete de backend.
- **CI**: se instala `src/frontend/requirements.txt` y se agrega el paso `pytest src/frontend/tests` en el job `Run Tests`. No se suma a `--cov=src/backend`.
- **Sonar**: `sonar.coverage.exclusions=src/frontend/**` para que el código nuevo de la web no cuente en la cobertura del Quality Gate (decisión del equipo: no exigir el umbral del backend), y `src/frontend/tests/**` en `sonar.exclusions`. El análisis estático (bugs, vulnerabilidades, code smells) sí aplica a `src/frontend`.

### 13. Desvíos de reglas del proyecto (decididos por el equipo)

- **Sin ADR nuevo.** `openspec/config.yaml` pide un ADR ante decisiones estructurales; el equipo decidió que, al ser una demo, las decisiones queden en este documento. **El ADR de la web se redacta en la Etapa III**, cuando se defina el frontend final (sesiones compartidas, CSRF, escalado, SSE de la sala de espera).
- **Sin cobertura mínima en Sonar** para `src/frontend` (ver decisión 12).

## Risks / Trade-offs

- [El lock de refresh es en memoria y solo vale con un proceso] → gunicorn con 1 worker y varios hilos; documentado. Pasar a varios workers exigiría un lock en Redis o un almacén de sesión con bloqueo (E3).
- [Sesión en filesystem se pierde si se borra el volumen] → aceptable en demo; el usuario vuelve a iniciar sesión.
- [Reutilizar la clave oculta tras un error de red podría enmascarar un cambio de intención] → solo se reutiliza en reenvíos del mismo formulario; tras error de negocio se rota la clave.
- [Un mapa de miles de asientos genera HTML muy pesado] → los eventos de demo son chicos; la web no pagina el mapa. Se anota en el README y en el backlog.
- [Un `hold_id` guardado puede quedar obsoleto si el backend lo venció o liberó] → el servidor manda: ante `HOLD_EXPIRED`, `HOLD_NOT_FOUND` o `STALE_VERSION` la web limpia el hold de la sesión.
- [Sin CSRF explícito] → `SameSite=Lax` mitiga el caso clásico; backlog E3.
- [CDN caído o bloqueado en la demo] → la página queda sin estilos ni HTMX; se anota en el README y la demo debe tener red. Se descartó empaquetar los archivos por la instrucción del equipo de usar CDN.
- [El Gateway puede cambiar un formato de error] → el normalizador cae a `UNEXPECTED_RESPONSE` con el estado y el `request_id` propio en lugar de fallar.

## Migration Plan

1. Rama `E1-feature/04-web` desde `Development`; PR hacia `Development` con CI verde y las dos aprobaciones.
2. Aditivo: no cambia contratos ni datos. El servicio `web` se levanta con `docker compose up -d web`; los demás servicios no necesitan reiniciarse.
3. Rollback: revertir el PR; quitar el servicio `web` de Compose no afecta al backend.

## Backlog para E2 / E3 (huecos del backend y mejoras detectadas)

| # | Hueco o mejora | Hoy en la web | Resolución propuesta | Etapa |
|---|---|---|---|---|
| 1 | Sin ocupación de asientos ni estado de zonas ("Disponible / Pocas / Agotado", ADR 011) | Mapa y zonas sin ocupación; 409 con mensaje claro | Endpoint de lectura de disponibilidad en Ticketing con caché de 2 a 5 s (ADR 004) y push SSE en eventos calientes | E2 |
| 2 | Sin listado de órdenes ni tickets del usuario | "Mis tickets" desde la sesión | `GET /orders` paginado en Ticketing | E2 |
| 3 | No se puede leer el hold activo ni extenderlo explícitamente | Hold activo en la sesión; extensión implícita en `POST /orders` | `GET /holds/active` y `POST /holds/{id}/extend` | E2 |
| 4 | Tickets y órdenes sin etiquetas legibles | Etiquetas guardadas en la sesión al retener | Incluir sección, fila y número en `Ticket` | E2 |
| 5 | Sin listado de usuarios para admin | Rol admin fuera de la web | `GET /admin/users` y pantalla de administración | E3 |
| 6 | Sin precio mínimo ni imágenes en el evento del listado | Sin precio en las tarjetas | Campos `price_from` e imagen en `EventResponse` (ADR 004: CDN) | E2 |
| 7 | Sin reportes de ventas para owner o admin (ADR 010) | No existe | Endpoint de ventas por evento | E3 |
| 8 | Formatos de error distintos entre servicios | Normalizador en la web | Unificar el formato de error en Ticketing y Payments | E2 |
| 9 | Búsqueda multicriterio, devoluciones y sala de espera | No existen | ADR 006, 008 y 003 | E3 |
| 10 | Edición y cancelación de eventos desde la web | No existen en la demo | Ampliar el panel de owner | E3 |
| 11 | CSRF con token, sesiones compartidas, varios workers, ADR del frontend | `SameSite=Lax`, filesystem, 1 worker | ADR de la web | E3 |

## Open Questions

- Versiones exactas de Flask-Session, HTMX y Pico.css: se fijan y se verifican al implementar.

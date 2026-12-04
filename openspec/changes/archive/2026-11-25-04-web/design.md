# Design — 04-web (ByteTicket)

## Context

El motivo y el alcance están en `proposal.md`. La demo se llama **ByteTicket** (nombre visible al usuario); el servicio de Compose es `web` y el paquete `web_app`. Estado de partida, verificado en `Development`:

- **Catalog y Ticketing no están conectados por eventos.** Catalog escribe `catalog.event.published.v1` en su outbox, pero no hay relay ni consumidor hacia Ticketing. El inventario comprable de Ticketing se carga con `src/backend/ticketing/scripts/seed_catalog.py`, que recibe un mensaje con ese formato (`python -m scripts.seed_catalog [ruta.json]`; sin argumento usa el evento de ejemplo `11111111-...`). Catalog genera sus propios identificadores al crear un evento, así que un evento creado desde la web **no** existe en Ticketing hasta que se lo siembre con sus ids reales. Retener sobre un evento no sembrado devuelve 404 `SEAT_NOT_FOUND` o `ZONE_NOT_FOUND`.
- Redis ya existe en Compose (`redis:7-alpine`, sin contraseña, healthcheck propio) y hoy no lo usa ningún servicio.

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
- No se agrega relay ni consumidor de `catalog.event.published.v1` hacia Ticketing (backlog E2); la web no intenta simular la integración, solo la deja visible y documentada.
- No se modifica ningún archivo bajo `src/backend/`, incluido `seed_catalog.py`: se lo invoca tal cual con un mensaje generado por la herramienta de demo.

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
    templates/             base.html (Pico + HTMX; <title> y encabezado "ByteTicket"), páginas y fragmentos
  scripts/
    catalog_to_seed.py     herramienta de demo: evento publicado (vía Gateway) -> mensaje de siembra
  tests/                   pytest con FakeGateway
  Dockerfile
```

`GatewayPort` es un `ABC` (misma convención que los servicios) y los tests inyectan `FakeGateway`, sin parchear internals. La web **no replica la arquitectura hexagonal completa**: no tiene dominio propio que proteger. Solo se aplica el puerto del Gateway y el aislamiento de paquetes con `import-linter`. Este desvío es consciente y queda registrado aquí.

### 3. Sesión de servidor en el Redis de Compose; lock en memoria; un worker

- **Almacén**: Flask-Session sobre el Redis que ya está en Compose, con `SESSION_REDIS_URL=redis://redis:6379/1` (base 1, no la 0) y `SESSION_KEY_PREFIX=byteticket:session:` para no mezclar claves con otros usos. Los tokens quedan en el servidor y se borran con la sesión (`PERMANENT_SESSION_LIFETIME` de 8 h). Se descartó el filesystem: exige un volumen propio y se pierde al recrear el contenedor, mientras que Redis ya está levantado y con healthcheck.
- **Desvío del ADR 004**: el ADR pide una instancia de Redis distinta por uso (caché, Waiting Room, estado). Compose tiene una sola instancia; se la comparte con base y prefijo propios. Es aceptable mientras ningún otro servicio la use y deja de serlo en E2 (caché) y E3 (sala de espera): ahí la web debe pasar a una instancia dedicada. Queda en el backlog.
- Cookie `HttpOnly`, `SameSite=Lax`, `Secure` configurable (desactivado en local por HTTP). Datos en la sesión de Flask: `role`, `email`, `active_hold`, `orders` (y `pending` solo mientras se completa el login). **Los tokens no van dentro de esa sesión**: viven en un almacén propio de Redis, con clave `byteticket:session:tokens:{sid}` (JSON con `access_token`, `refresh_token` y `access_expires_at`; TTL igual a la vida de la sesión) que solo escriben el login, el refresh y el logout. Motivo: Flask-Session guarda la sesión **completa** al final de cada request; un request que arrancó antes de un refresh devolvería a Redis el refresh token viejo y, como es de un solo uso, su reutilización revocaría toda la familia (ADR 010). Un test lo cubre (request lento que termina después del refresh).
- **Gunicorn con `-w 1 --threads 4`** (`gthread`). Mover la sesión a Redis resuelve el almacenamiento compartido, **pero no el lock del refresh**: el lock por sesión es un `threading.Lock` en memoria y solo serializa hilos del mismo proceso. Con dos workers, dos requests de la misma sesión podrían caer en procesos distintos y rotar el refresh token a la vez, y el segundo uso revocaría toda la familia (ADR 010). Por eso se fija un solo worker; los 4 hilos alcanzan para la concurrencia de una demo (poll de 2 s más navegación). Pasar a varios workers exige un lock distribuido (`SET NX PX` en Redis con relectura de la sesión), que queda en E3.
- **Redis caído**: la web no puede leer ni escribir la sesión; responde 503 con un mensaje de sesión no disponible y el `request_id`, sin 500 ni traza. `GET /health` no depende de Redis ni del Gateway (indica que el proceso vive); la indisponibilidad se ve en la bitácora.

### 4. Renovación del access token con lock por sesión

Se renueva de forma proactiva: antes de cada llamada autenticada, si faltan menos de 30 segundos para `access_expires_at`. Dentro del lock de esa sesión se **relee el almacén de tokens** y se vuelve a evaluar; si otro hilo ya renovó, se usa el token nuevo. Quien renueva **persiste los tokens nuevos antes de soltar el lock**, de modo que quien espera siempre los ve. El registro de locks usa referencias débiles (no crece sin límite) y cada hilo mantiene su lock referenciado durante toda la sección crítica. Mientras un hilo renueva, el cliente del Gateway no envía ningún token (el refresh nunca lleva el access token vencido).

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
    W->>W: guarda los tokens nuevos en el almacen de tokens
    W->>L: A libera
    W->>L: B adquiere, relee la sesion
    Note over W: token vigente: B no llama a refresh
    W->>G: GET/POST con Authorization nuevo (A y B)
```

Si `POST /auth/refresh` responde 401, se borran los tokens, se destruye la sesión, se avisa "Tu sesión expiró" y se redirige al login (con `next` si el request era un GET); un fallo transitorio (503, timeout) conserva la sesión y muestra la página de servicio no disponible. No hay reintento reactivo ante un 401 de otra llamada: una mutación no se reintenta a ciegas. Se descarta renovar solo al recibir 401 (obliga a reintentar la petición, riesgoso en POST).

**Timeouts.** El Gateway aplica 5 s por defecto a sus upstreams y responde 504 `UPSTREAM_TIMEOUT`. La web usa un timeout propio mayor (`GATEWAY_TIMEOUT_S`, por defecto 10 s) para recibir ese 504 normalizado en lugar de cortar antes. `Authorization` se reenvía en las rutas públicas: el Gateway no valida el token ahí pero lo transmite, y Catalog lo usa como autenticación opcional.

### 5. Normalizador de errores y mensajes

`normalize_error(status, headers, body, request_id)` devuelve `ApiError(status, code, message, request_id, retry_after)`:

1. Si el JSON tiene la clave `error` (objeto) → toma `code`, `message`, `request_id` de ahí.
2. Si el JSON tiene `code` a nivel raíz → formato plano de Ticketing.
3. Si el JSON tiene `detail` (validación de FastAPI sin el wrapper) → `VALIDATION_ERROR`.
4. Otro cuerpo (HTML, vacío) → `UNEXPECTED_RESPONSE`, conservando el estado.
5. `httpx.TimeoutException` → 504 `UPSTREAM_TIMEOUT`; `httpx.HTTPError` → 503 `UPSTREAM_UNAVAILABLE`. El `ApiError` conserva ese estado (504 o 503), pero **la página siempre responde 503**: los dos códigos de transporte se presentan como "servicio no disponible" (el spec fija HTTP 503 para ambos). Un `ApiError` de negocio que llega sin ser atendido por la vista conserva su propio estado de 400 a 599 (cualquier otro valor se presenta como 502), con el mensaje en español y el `request_id`.

`Retry-After` se lee del encabezado si existe. El catálogo de mensajes en español cubre, como mínimo: `UNAUTHENTICATED`, `FORBIDDEN`, `INVALID_CREDENTIALS`, `EMAIL_ALREADY_EXISTS`, `SEAT_UNAVAILABLE`, `ZONE_SOLD_OUT`, `SEAT_NOT_FOUND` y `ZONE_NOT_FOUND` (venta no habilitada, decisión 14), `LIMIT_EXCEEDED`, `HOLD_EXPIRED`, `HOLD_NOT_FOUND`, `STALE_VERSION`, `HOLD_HAS_ORDER`, `IDEMPOTENCY_IN_PROGRESS`, `IDEMPOTENCY_KEY_REUSED`, `PAYMENTS_UNAVAILABLE`, `SECTION_ALREADY_EXISTS`, `UPSTREAM_UNAVAILABLE`, `UPSTREAM_TIMEOUT`. Un código desconocido muestra el mensaje genérico "No pudimos completar la operación." seguido del `message` original entre paréntesis (si viene) y el `request_id`.

### 6. Idempotency-Key en campo oculto

Al renderizar el formulario de selección y el de confirmación se genera un UUID v4 y se pone en `<input type="hidden" name="idempotency_key">`. El POST usa ese valor como `Idempotency-Key`, de modo que doble clic y reenvío del navegador reutilizan la clave (y Ticketing devuelve la respuesta almacenada). Ante un **error de negocio** (409 de inventario, 422) la plantilla se vuelve a renderizar con una clave nueva, porque es una intención distinta. Ante `IDEMPOTENCY_IN_PROGRESS` se conserva la clave. También se conserva cuando **el resultado es incierto**: una falla de transporte (503/504 hacia el Gateway) al crear el hold o la orden, y `PAYMENTS_UNAVAILABLE` al confirmar; reintentar con la misma clave es seguro porque Ticketing devuelve la respuesta ya registrada en lugar de duplicar la compra. El servidor valida que sea un UUID; si falta o es inválido, genera una nueva y no llama con la ausente (el backend respondería 422 `IDEMPOTENCY_KEY_REQUIRED`).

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
- **Evento publicado pero no sembrado en Ticketing.** Ver la decisión 14. `POST /holds` responde 404 `SEAT_NOT_FOUND` o `ZONE_NOT_FOUND`; la web lo traduce a "este evento todavía no tiene inventario de venta habilitado en la demo" y no guarda hold.
- **Etiquetas de asiento.** Al crear el hold la web ya tiene el layout de las secciones numeradas del evento (lo necesitó para dibujar el mapa); arma un mapa `seat_id → "<sección>, fila X, asiento N"` y `zone_id → nombre de la zona` y lo guarda en `active_hold.labels`. No hace falta otra llamada a Catalog al mostrar tickets. El valor es solo de presentación: los identificadores que se envían siguen siendo los ids reales.
- **Hold activo en la sesión (hueco: no hay lectura del hold).** Solo hay un hold activo por sesión; crear otro mientras hay uno **vigente y sin orden** lo pide confirmar o liberar primero (un hold vencido o ya convertido en orden no bloquea). **Al confirmar, el hold no se borra de la sesión: se marca con su `order_id`.** Así un doble clic o un reenvío del formulario vuelve a llamar a `POST /orders` con el mismo `hold_id` y la misma clave y obtiene la misma orden (la orden se registra una sola vez en la sesión); la página del hold ya confirmado redirige a su orden. Ante `HOLD_EXPIRED` o `HOLD_NOT_FOUND` al confirmar, o `STALE_VERSION`, `HOLD_HAS_ORDER` o `HOLD_NOT_FOUND` al liberar, el hold se borra de la sesión (sin un endpoint de lectura no hay forma de recuperar su versión vigente) y se informa al usuario. Un 401 del Gateway en cualquier llamada autenticada se trata como sesión vencida. Si la sesión se pierde, el hold queda en el backend y expira por TTL (10 min).
- **Extensión del hold.** No hay endpoint: ocurre dentro de `POST /orders` (+3 min, una vez). La cuenta regresiva usa `held_until` del hold; el servidor es la autoridad (`409 HOLD_EXPIRED`).
- **Cuenta regresiva.** `<time>` con `data-until` y un script inline de pocas líneas que actualiza el texto cada segundo. No usa CSS propio. Se descartó que HTMX consulte cada segundo por ser ruido innecesario.
- **Poll del pago.** `hx-get` con `hx-trigger="every 2s"`; el fragmento de un estado final no incluye el trigger, con lo que HTMX deja de consultar. Tiempo máximo de seguimiento: 60 s contados desde que se creó la orden (guardado en la sesión); pasado ese tiempo el fragmento ofrece un botón "Actualizar". Una orden que no está en la sesión tampoco hace polling automático (solo el botón). **Los fragmentos siempre responden 200**: HTMX no reemplaza respuestas 4xx/5xx, así que un error transitorio al consultar se muestra dentro del fragmento con un botón "Reintentar"; solo un 401 redirige al login.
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
- Participantes: un texto por línea con formato `nombre:rol`; el rol es lo que sigue al **último** `:`, así que un nombre puede contener dos puntos ("Orquesta: Sinfónica:Director").
- Filas de una sección numerada: un texto por línea `fila:cantidad`, por ejemplo `A:10`. Un formato inválido se rechaza en la web sin llamar al Gateway.
- Precio: se ingresa en unidades de moneda (`15000`, `15000,50` o `15000.5`; sin separador de miles, para que `15.000` no se lea como quince) y se convierte a `price_cents` con aritmética entera (sin `float`: `19,99` da 1999). Un precio mal formado se rechaza en la web sin llamar al Gateway.
- Tras publicar, la web confirma "Publicado en Catalog" y aclara que **la venta no está habilitada hasta sembrar el inventario en Ticketing** (decisión 14). El owner no tiene botón de compra: el flujo owner termina en la publicación.
- Rutas del panel (solo `event_owner`; un cliente recibe 403 sin llamar al Gateway): `/owner/events` (listado con filtro por estado y paginación), `/owner/events/new`, `/owner/events/<id>` (página del evento con sus secciones, el formulario de alta y el botón de publicar), `POST .../sections` y `POST .../publish`. Un `datetime-local` o una fila inválidos, o un participante sin rol, se rechazan en la web con el formulario conservado (422); los rechazos 409/422 del Catalog se traducen a un mensaje en español (con el detalle del campo en los 422 de validación) y los 403 de ownership son una página 403 propia. Publicar sin secciones deja el evento en borrador y lo explica; el aviso de venta no habilitada es permanente en la página de un evento publicado (no solo un flash).
- El detalle de un evento propio en `DRAFT` se pide con `Authorization` (el Gateway lo permite a owner/admin en la ruta pública con autenticación opcional).

### 10. Marca, observabilidad y caché

- **Marca**: todas las páginas extienden `base.html`, cuyo `<title>` es "<página> · ByteTicket" y cuyo encabezado visible (`<header>` con el enlace a inicio) muestra "ByteTicket". Una prueba verifica ambos en varias páginas.

- `before_request` genera o acepta un `X-Request-ID` (acepta el recibido si cumple `^[A-Za-z0-9._-]{1,64}$`, la misma regla del Gateway; si no, genera un UUID), lo guarda en `g` y se envía en cada llamada al Gateway. `after_request` lo devuelve, agrega `Cache-Control: no-store` a las respuestas dinámicas y escribe **una línea JSON** a stdout (`request_id`, `method`, `route`, `status`, `duration_ms`, `user_role`). Nunca se registran cuerpos, tokens, cookies ni contraseñas. No hay `auth_ms` ni trazas OpenTelemetry (fuera de alcance).
- Los recursos estáticos son solo los de CDN: **Pico.css y HTMX con versión exacta fijada** (sin `latest` ni rangos) y atributo `integrity` (SRI) con `crossorigin`; los hashes se calculan al implementar y se verifican en el navegador. Las páginas dinámicas van con `no-store` (ADR 004).

### 11. Seguridad acotada a una demo

- **Cambio de cuenta.** `/login` no redirige con una sesión abierta: muestra el formulario y con qué cuenta se está (si redirigiera en silencio, quien está como cliente e intenta "entrar como owner" seguiría siendo el cliente sin enterarse). Al iniciar sesión sobre una sesión abierta, y solo después de validar las credenciales nuevas, se revoca el refresh token anterior en el Gateway (mejor esfuerzo) y se borra su clave de tokens; un login fallido no toca la sesión actual. El encabezado muestra el email y el tipo de cuenta.
- Sin JWT en el navegador, cookie `HttpOnly` + `SameSite=Lax`. **Al iniciar sesión se rota el identificador de la sesión** (fijación de sesión). Un login que devuelve un rol no soportado (`admin`) revoca en el Gateway el refresh token recién emitido y no deja sesión. El destino `next` del login solo admite rutas internas (sin esquema, host, `//` ni `\`). No se implementa token CSRF: `SameSite=Lax` bloquea el envío de la cookie en POST entre sitios, que es el vector de CSRF clásico. Se registra como backlog E3 (token CSRF con HTMX).
- El HTML se genera con autoescape de Jinja; los datos del usuario (título, descripción) nunca se marcan `|safe`.
- Redirecciones posteriores al login solo hacia rutas internas (parámetro `next` validado como ruta relativa).
- Sin datos de tarjeta (ADR 009): la web no tiene formularios de pago.

### 12. Infraestructura, calidad y CI

- **Dockerfile** `src/frontend/Dockerfile` (Python 3.12 slim, `curl` para el healthcheck, `gunicorn -w 1 --threads 4`, ver decisión 3).
- **Compose**: servicio `web` con `GATEWAY_URL=http://gateway:8000`, `WEB_SECRET_KEY`, `SESSION_REDIS_URL=redis://redis:6379/1`, `SESSION_KEY_PREFIX`, `WEB_PORT` (por defecto 8080, el 8000 es del Gateway), `depends_on` del Gateway y de Redis (`service_healthy`) y healthcheck sobre `GET /health`. Sin volumen propio. Se monta `./src/frontend/tests` como en los demás servicios.
- **Tests**: en `src/frontend/tests`, sin `__init__.py` y con `--import-mode=importlib`, para no chocar con el paquete `tests` del backend; se ejecutan en una invocación **separada** de pytest. Se agrega `src/frontend` al `pythonpath` de `pyproject.toml` y `web_app` a `known-first-party` de Ruff.
- **import-linter**: `web_app` entra en el contrato `independence` junto a los servicios, y un contrato `forbidden` impide que `web_app` importe cualquier paquete de backend.
- **CI**: se instala `src/frontend/requirements.txt` y se agrega el paso `pytest src/frontend/tests` en el job `Run Tests`. No se suma a `--cov=src/backend`.
- **Sonar**: se agrega `src/frontend/**` a `sonar.exclusions` (decisión del equipo). La web queda **fuera de todo el análisis de SonarCloud**: sin cobertura y también sin análisis estático (bugs, vulnerabilidades, code smells). Es **deuda técnica** y se resuelve en E3 (ver decisión 13 y backlog). Lo que sigue cubriendo a la web en el PR: Ruff sobre todo el repo, `import-linter`, los tests del frontend y la revisión de Gemini (que filtra el diff a `src/`).
- **Tests en el CI**: siguen corriendo en un paso separado del job `Run Tests`; el paso falla el PR si algún test falla. No generan reporte de cobertura para Sonar.

### 13. Desvíos de reglas del proyecto (decididos por el equipo)

- **Sin ADR nuevo.** `openspec/config.yaml` pide un ADR ante decisiones estructurales; el equipo decidió que, al ser una demo, las decisiones queden en este documento. **El ADR de la web se redacta en la Etapa III**, cuando se defina el frontend final (sesiones compartidas, CSRF, escalado, SSE de la sala de espera).
- **`src/frontend/**` excluido de SonarCloud** (ver decisión 12). Es deuda técnica registrada: en E3, con el ADR de la web, se quita la exclusión, se genera `coverage.xml` del frontend y se define el umbral.
- **Redis compartido con base y prefijo propios** en lugar de una instancia dedicada (ADR 004); se corrige en E2/E3 (ver decisión 3).

### 14. Alcance de la demo: Catalog no alimenta a Ticketing

- **Situación**: `catalog.event.published.v1` queda en el outbox de Catalog sin relay; Ticketing solo conoce los eventos que se le siembran con `seed_catalog.py`. Esto es una limitación de la Etapa I, no un defecto de la web.
- **Qué muestra la demo**:
  - **Flujo cliente**: listado, detalle, hold, orden y pago **sobre eventos sembrados** en Ticketing. Un evento que está en Catalog pero no en Ticketing se ve en el listado y su detalle, pero al retener la web informa que todavía no tiene inventario de venta (404 `SEAT_NOT_FOUND` o `ZONE_NOT_FOUND`).
  - **Flujo owner**: creación, secciones y publicación **en Catalog**, sin compra.
- **Puente de demo (`scripts/catalog_to_seed.py`)**: lee un evento publicado por el Gateway (`GET /events/{id}`, `/sections`, `/seats`, rutas públicas) y escribe un JSON con el formato de `catalog.event.published.v1`: `event_id`, `owner_id`, `currency`, `limits` (6 asientos y 8 entradas de zona, valores del ADR 011), `hold_ttl_seconds` 600 y `sections` con `section_id`, `type`, `price_minor` (= `price_cents`), `seats` (`seat_id`, `row`, `number`) o `capacity`. No importa nada de `src/backend` (import-linter). El archivo se siembra con el script existente, sin modificarlo:

  ```
  # 1) generar el mensaje (stdout: un JSON de una línea; los avisos de Compose van por stderr)
  docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> > seed.json
  # 2) sembrar Ticketing con el script existente, sin modificarlo
  docker compose run --rm -T -v "$PWD/seed.json:/tmp/seed.json:ro" ticketing python -m scripts.seed_catalog /tmp/seed.json
  # o, sin archivo intermedio:
  docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> \
    | docker compose run --rm -T ticketing sh -c 'cat > /tmp/seed.json && python -m scripts.seed_catalog /tmp/seed.json'
  ```

  Verificado contra el stack real (tarea 7.3): un evento creado y publicado desde la web como owner no se puede retener antes de la siembra ("todavía no está habilitada en la demo") y sí después; ambas variantes funcionan y la siembra es idempotente (sembrar dos veces no duplica filas). Códigos de salida del script: 0 éxito, 1 error (evento inexistente o no publicado, sin secciones, monedas mezcladas, Gateway inalcanzable) y 2 uso incorrecto. Ojo: `docker compose run` arranca las dependencias del servicio (`depends_on`), así que para probar el caso "Gateway caído" hay que usar `--no-deps`.

  Alternativa descartada: documentar solo el evento de ejemplo `11111111-...` de `seed_catalog.py`. Ese evento no existe en Catalog (sus ids no los genera Catalog) y la web solo lista eventos de Catalog, así que no serviría para el recorrido completo. Alternativa descartada: modificar `seed_catalog.py` o agregar un consumidor en Ticketing, porque la instrucción del equipo es no tocar el backend.
- **Qué se documenta**: el README de ByteTicket abre con este alcance, explica los dos comandos de siembra y avisa que un evento nuevo del owner no es comprable hasta sembrarlo. La resolución definitiva (relay y consumidor) está en el backlog de E2.

## Risks / Trade-offs

- [El lock de refresh es en memoria y solo vale con un proceso, aunque la sesión esté en Redis] → `gunicorn -w 1 --threads 4`; documentado en la decisión 3. Pasar a varios workers exige un lock distribuido en Redis (E3).
- [Las sesiones viven en el Redis compartido de Compose] → base 1 y prefijo propios; si Redis se reinicia sin persistencia se pierden las sesiones y el usuario vuelve a iniciar sesión; si cae, la web responde 503 con mensaje claro. Se pasa a una instancia dedicada en E2/E3.
- [Un evento publicado por el owner no es comprable porque Ticketing no recibe el evento] → limitación de E1 documentada en el README; la web informa el motivo y la herramienta `catalog_to_seed.py` permite sembrarlo para la demo.
- [`src/frontend/**` fuera de SonarCloud: sin cobertura ni análisis estático] → deuda técnica explícita; mitigada por Ruff, import-linter, tests en el CI y la revisión de Gemini; se resuelve en E3.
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
| 11 | CSRF con token, lock distribuido para varios workers, ADR del frontend | `SameSite=Lax`, lock en memoria, `-w 1 --threads 4` | ADR de la web | E3 |
| 12 | Catalog no alimenta a Ticketing: `catalog.event.published.v1` queda en el outbox sin relay ni consumidor (ADR 009: el relay se conecta con el primer consumidor) | Compra solo sobre eventos sembrados con `seed_catalog.py`; el owner publica sin compra; puente `catalog_to_seed.py` | Relay del outbox de Catalog a RabbitMQ y consumidor en Ticketing que siembre el inventario | E2 |
| 13 | `src/frontend/**` excluido de SonarCloud (sin cobertura ni análisis estático) | Excluido en `sonar.exclusions`; tests en el CI | Quitar la exclusión, generar cobertura del frontend y fijar el umbral | E3 |
| 14 | Redis compartido entre sesiones y otros usos (ADR 004 pide instancias separadas) | Base 1 y prefijo `byteticket:session:` en el Redis de Compose | Instancia de Redis dedicada a sesiones | E2/E3 |
| 15 | Ticketing y Payments no migran su esquema al arrancar (Identity y Catalog sí, con `alembic upgrade head` en su `CMD`): sobre una base vacía fallan en segundo plano con `relation "orders" does not exist` hasta migrar a mano | Paso manual documentado en el README tras un reseteo | Ejecutar `alembic upgrade head` en el arranque de ambos servicios, como los otros dos | E2 |

## Open Questions

- Versiones exactas de Flask-Session, HTMX y Pico.css: se fijan y se verifican al implementar.

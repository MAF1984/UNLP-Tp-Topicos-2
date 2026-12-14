# gateway-rbac Specification

## Purpose

Centraliza en el API Gateway el enrutamiento declarativo, la validación stateless de JWT y el control de acceso por roles con denegación por defecto, protegiendo las rutas sin llamar a Identity en cada solicitud.

## Requirements

### Requirement: Tabla declarativa de rutas con denegación por defecto
El Gateway SHALL resolver cada solicitud contra una tabla de rutas antes de autenticar, respondiendo 404 `ROUTE_NOT_FOUND` o 405 `METHOD_NOT_ALLOWED` sin invocar upstreams. Las rutas públicas SHALL incluir salud, endpoints públicos de Identity y consulta de catálogo (`/events`), declarando `GET /events/mine` antes de `GET /events/{event_id}`.

#### Scenario: Ruta o método no registrado
- **WHEN** se invoca una ruta inexistente o con un método no declarado, con o sin token
- **THEN** responde HTTP 404 `ROUTE_NOT_FOUND` o HTTP 405 `METHOD_NOT_ALLOWED` sin autenticar ni invocar servicios internos

#### Scenario: Rutas públicas
- **WHEN** un cliente anónimo invoca `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh` o `GET /.well-known/jwks.json`
- **THEN** el Gateway permite el paso sin exigir `Authorization`

#### Scenario: Authorization inválido en ruta pública
- **WHEN** una ruta pública recibe un header `Authorization` malformado o expirado
- **THEN** el Gateway lo ignora y procesa la solicitud como anónima

#### Scenario: Rutas públicas de catálogo
- **WHEN** un cliente anónimo invoca `GET /events`, `GET /events/{event_id}`, `GET /events/{event_id}/sections` o `GET /events/{event_id}/sections/{section_id}/seats`
- **THEN** el Gateway permite el paso sin exigir `Authorization` y reenvía la solicitud al upstream `catalog`

#### Scenario: Ruta o método no registrado en catálogo
- **WHEN** se invoca `DELETE /events/{event_id}` (método no declarado)
- **THEN** el Gateway responde HTTP 405 `METHOD_NOT_ALLOWED` sin autenticar ni invocar al upstream `catalog`

### Requirement: Validación stateless de JWT
En rutas protegidas el Gateway SHALL validar localmente firma, `exp` (con tolerancia de reloj de 30 s), `iss` y `aud`, aceptando solo ES256 y rechazando `none` y algoritmos simétricos.

#### Scenario: Token válido
- **GIVEN** que el JWKS con el `kid` del token está en caché
- **WHEN** se invoca una ruta protegida con `Authorization: Bearer <jwt_valido>`
- **THEN** valida sin consultar a Identity y expone `sub` y `role` al contexto del request

#### Scenario: Token inválido
- **WHEN** falta el header, el token está malformado, expirado, con firma, `iss` o `aud` incorrectos, o usa `alg` distinto de ES256
- **THEN** responde HTTP 401 `UNAUTHENTICATED` con header `WWW-Authenticate: Bearer` sin invocar upstreams

### Requirement: Resiliencia de claves JWKS
El Gateway SHALL cachear el JWKS 10 minutos y refrescarlo ante un `kid` desconocido como máximo una vez cada 30 s. Con caché vigente SHALL seguir validando aunque Identity esté caído.

#### Scenario: kid desconocido repetido
- **WHEN** llegan muchas solicitudes con `kid` inexistente
- **THEN** el Gateway consulta el JWKS a lo sumo una vez por ventana de 30 s y responde 401 a las demás

#### Scenario: Identity caído con caché fría
- **GIVEN** que el JWKS nunca se obtuvo y Identity no responde
- **WHEN** se invoca una ruta protegida
- **THEN** responde HTTP 503 `AUTH_UNAVAILABLE`, mientras las rutas públicas siguen operando

### Requirement: Autorización por rol
El Gateway SHALL permitir una ruta protegida solo si el `role` del token está en los roles de su política: `GET /auth/me` y `POST /auth/logout` para cualquier rol; `/admin/*` solo para `admin`; y las rutas de gestión de catálogo (`/events/mine`, creación/edición/publicación/cancelación de eventos y alta/edición/borrado de secciones) solo para `event_owner` y `admin`.

#### Scenario: Rol autorizado
- **WHEN** un `admin` invoca `GET /admin/ping`
- **THEN** el Gateway responde HTTP 200 localmente, sin proxy, con `{"status": "ok", "role": "admin"}`

#### Scenario: Rol insuficiente
- **WHEN** un `client` o `event_owner` invoca una ruta exclusiva de `admin`
- **THEN** responde HTTP 403 con `error.code = "FORBIDDEN_ROLE"` sin invocar upstreams

#### Scenario: Client rechazado al crear o borrar en catálogo desde Gateway
- **WHEN** un usuario autenticado con rol `client` invoca `POST /events` o `DELETE /events/{event_id}/sections/{section_id}`
- **THEN** el Gateway responde HTTP 403 con `error.code = "FORBIDDEN_ROLE"` sin invocar al upstream `catalog`

#### Scenario: Event owner autorizado en Gateway para gestionar catálogo
- **WHEN** un usuario autenticado con rol `event_owner` o `admin` invoca `POST /events`, `GET /events/mine` o `DELETE /events/{event_id}/sections/{section_id}`
- **THEN** el Gateway permite el paso y reenvía la solicitud al upstream `catalog`

### Requirement: Proxy seguro hacia Identity
El Gateway SHALL reenviar las rutas de Identity propagando `Authorization`, `X-Request-ID` y `traceparent`, eliminando headers `X-User-*` del cliente y hop-by-hop, con timeout de 5 s y body máximo de 1 MiB.

#### Scenario: Reenvío exitoso y headers falsificados
- **WHEN** un cliente invoca `POST /auth/login` enviando además `X-User-Id` y `X-User-Role`
- **THEN** Identity no recibe esos headers y el Gateway devuelve su código y cuerpo sin alterarlos

#### Scenario: Identity caído o lento
- **WHEN** Identity rechaza la conexión o no responde en 5 s
- **THEN** responde HTTP 503 `UPSTREAM_UNAVAILABLE` o HTTP 504 `UPSTREAM_TIMEOUT` sin exponer detalles internos

#### Scenario: Body excesivo
- **WHEN** el body supera 1 MiB
- **THEN** responde HTTP 413 `PAYLOAD_TOO_LARGE` sin reenviar la solicitud

### Requirement: Proxy seguro hacia Catalog con path normalizado
El Gateway SHALL reenviar las rutas de Catalog al upstream `catalog` usando el path normalizado (sin slash final redundante para evitar redirects 307 con hosts internos), propagando `Authorization`, `X-Request-ID` y `traceparent`, eliminando headers `X-User-*` y hop-by-hop, con timeout de 5 s y body máximo de 1 MiB.

#### Scenario: Reenvío exitoso, path normalizado y sanitización de headers hacia Catalog
- **WHEN** un `event_owner` invoca `POST /events/` enviando además `X-User-Id: spoofed` y `X-User-Role: admin`
- **THEN** el Gateway reenvía a `/events` sin headers `X-User-*`, propaga `Authorization`, `X-Request-ID` y `traceparent`, y devuelve la respuesta de Catalog sin redirect 307

#### Scenario: Catalog caído o lento
- **WHEN** el upstream `catalog` rechaza la conexión o excede el timeout de 5 s
- **THEN** el Gateway responde HTTP 503 `UPSTREAM_UNAVAILABLE` o HTTP 504 `UPSTREAM_TIMEOUT` sin exponer detalles internos

### Requirement: Rutas de lectura de Ticketing en la tabla declarativa
La tabla de rutas del Gateway SHALL declarar `GET /events/{event_id}/availability` como pública hacia el upstream `ticketing` y `GET /orders` como exclusiva del rol `client` hacia el upstream `ticketing`, sin alterar el enrutamiento de las rutas de Catalog que comparten el prefijo `/events/{event_id}`.

#### Scenario: Disponibilidad pública hacia Ticketing
- **WHEN** un visitante anónimo invoca `GET /events/{event_id}/availability`
- **THEN** el Gateway reenvía la solicitud a `ticketing` sin exigir JWT y devuelve su respuesta

#### Scenario: Detalle del evento sigue en Catalog
- **WHEN** un visitante invoca `GET /events/{event_id}`
- **THEN** el Gateway lo reenvía a `catalog`, no a `ticketing`

#### Scenario: Listado de órdenes por rol
- **GIVEN** un usuario con rol `event_owner`
- **WHEN** invoca `GET /orders`
- **THEN** el Gateway responde 403 sin contactar a Ticketing
- **AND** con rol `client` reenvía a `ticketing` con las cabeceras de identidad reescritas

### Requirement: Ruta pública de búsqueda de eventos
La tabla declarativa de rutas del Gateway SHALL declarar `GET /events/search` como pública hacia el upstream `catalog`, antes de `GET /events/{event_id}`, de modo que `search` no se interprete como un identificador de evento ni se altere el enrutamiento de las demás rutas de Catalog.

#### Scenario: Búsqueda anónima hacia Catalog
- **WHEN** un visitante anónimo invoca `GET /events/search?q=jazz&page=2`
- **THEN** el Gateway reenvía la solicitud a `catalog` con su path y su query, sin exigir JWT, y devuelve su respuesta con `X-Cache`

#### Scenario: El detalle sigue en Catalog
- **WHEN** un visitante invoca `GET /events/{event_id}` con un UUID válido
- **THEN** el Gateway lo reenvía a `catalog` como antes

### Requirement: Rutas de la sala de espera virtual
La tabla declarativa de rutas del Gateway SHALL declarar `POST /waiting-room/events/{event_id}/join`, `GET /waiting-room/events/{event_id}/position` y `DELETE /waiting-room/events/{event_id}/position` como privadas, solo para el rol `client` y hacia el upstream `waiting-room`. El Gateway SHALL reenviar `X-Admission-Token` a Ticketing sin modificarlo.

#### Scenario: Cliente en la cola
- **WHEN** un cliente autenticado invoca `POST /waiting-room/events/{event_id}/join`
- **THEN** el Gateway reenvía la solicitud a `waiting-room` con su JWT y devuelve su respuesta

#### Scenario: Sin credenciales o con otro rol
- **WHEN** se invoca una ruta de la sala de espera sin JWT, o con rol `admin` o `event_owner`
- **THEN** el Gateway responde HTTP 401 o HTTP 403 sin consultar al upstream

#### Scenario: Token de admisión en la compra
- **WHEN** un cliente invoca `POST /holds` con `X-Admission-Token`
- **THEN** el Gateway reenvía la cabecera intacta a `ticketing`

### Requirement: Rutas RBAC de devoluciones hacia Ticketing
El API Gateway SHALL declarar en su tabla de rutas los endpoints de devoluciones dirigidos al upstream `ticketing`, aplicando verificación JWT ES256 y control estricto por rol:
- `POST /refunds`: solo rol `client`
- `GET /refunds` y `GET /refunds/{refund_id}`: roles `client` y `admin`
- `POST /refunds/{refund_id}/approve` y `POST /refunds/{refund_id}/reject`: solo rol `admin`

#### Scenario: Control de acceso por rol en rutas de devoluciones
- **WHEN** un `client` intenta invocar `POST /refunds/{refund_id}/approve` o `POST /refunds/{refund_id}/reject`
- **THEN** el API Gateway rechaza la solicitud con HTTP 403 `FORBIDDEN_ROLE` sin reenviarla a `Ticketing`

#### Scenario: Propagación de Authorization e Idempotency-Key hacia Ticketing
- **WHEN** un `client` autenticado invoca `POST /refunds` con `Idempotency-Key` o un `admin` invoca `POST /refunds/{refund_id}/approve`
- **THEN** el API Gateway reenvía la solicitud al upstream `ticketing` preservando `Authorization`, `Idempotency-Key`, `X-Request-ID` y `traceparent`, y descartando cabeceras `X-User-*`

### Requirement: Ruta administrativa de listado de usuarios hacia Identity
La tabla declarativa de rutas del API Gateway SHALL declarar `GET /admin/users` como ruta protegida exclusiva para el rol `admin` dirigida al upstream `identity`, propagando `Authorization`, `X-Request-ID`, `traceparent` y los parámetros de consulta (`q`, `role`, `page`, `page_size`), y descartando cabeceras `X-User-*`.

#### Scenario: Administrador consulta GET /admin/users vía Gateway
- **GIVEN** un `admin` autenticado con JWT ES256 válido
- **WHEN** invoca `GET /admin/users?q=cliente&page=1`
- **THEN** el Gateway reenvía la solicitud al upstream `identity` preservando la query y `Authorization`, y devuelve HTTP 200 con la página de usuarios

#### Scenario: Cliente u organizador rechazado en GET /admin/users
- **WHEN** un usuario con rol `client` o `event_owner` invoca `GET /admin/users`
- **THEN** el Gateway responde HTTP 403 `FORBIDDEN_ROLE` sin contactar al upstream `identity`

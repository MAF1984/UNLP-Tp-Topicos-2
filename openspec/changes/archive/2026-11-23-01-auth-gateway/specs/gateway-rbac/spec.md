# Spec Delta: gateway-rbac

## Purpose

Centraliza en el API Gateway el enrutamiento declarativo, la validación stateless de JWT y el control de acceso por roles con denegación por defecto, protegiendo las rutas sin llamar a Identity en cada solicitud.

## ADDED Requirements

### Requirement: Tabla declarativa de rutas con denegación por defecto
El Gateway SHALL resolver cada solicitud contra una tabla de rutas (método, plantilla, acceso público o roles permitidos, upstream) antes de autenticar. Una ruta no registrada SHALL responder 404 `ROUTE_NOT_FOUND` y un método no permitido 405, sin invocar upstreams.

#### Scenario: Ruta o método no registrado
- **WHEN** se invoca una ruta inexistente o con un método no declarado, con o sin token
- **THEN** responde HTTP 404 `ROUTE_NOT_FOUND` o HTTP 405 `METHOD_NOT_ALLOWED` sin autenticar ni invocar servicios internos

#### Scenario: Rutas públicas
- **WHEN** un cliente anónimo invoca `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh` o `GET /.well-known/jwks.json`
- **THEN** el Gateway permite el paso sin exigir `Authorization`

#### Scenario: Authorization inválido en ruta pública
- **WHEN** una ruta pública recibe un header `Authorization` malformado o expirado
- **THEN** el Gateway lo ignora y procesa la solicitud como anónima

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
El Gateway SHALL permitir una ruta protegida solo si el `role` del token está en los roles de su política: `GET /auth/me` y `POST /auth/logout` para cualquier rol; `/admin/*` solo para `admin`.

#### Scenario: Rol autorizado
- **WHEN** un `admin` invoca `GET /admin/ping`
- **THEN** el Gateway responde HTTP 200 localmente, sin proxy, con `{"status": "ok", "role": "admin"}`

#### Scenario: Rol insuficiente
- **WHEN** un `client` o `event_owner` invoca una ruta exclusiva de `admin`
- **THEN** responde HTTP 403 con `error.code = "FORBIDDEN_ROLE"` sin invocar upstreams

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

# Proposal: 01-auth-gateway

## Why

La plataforma atiende tres perfiles con permisos distintos (`admin`, `event_owner`, `client`) y necesita trazabilidad completa de cada solicitud HTTP desde el borde. Antes del catálogo y las compras de la Etapa I hace falta un `Identity Service` desacoplado y un `API Gateway` que autentique de forma stateless, aplique RBAC con denegación por defecto y registre una bitácora HTTP estructurada y sanitizada.

## What Changes

- **Nuevo microservicio `Identity Service` (`src/backend/identity/`)**, hexagonal, sobre el esquema aislado `identity` de PostgreSQL con credenciales propias:
  - Registro (`client`, `event_owner`), login, refresh rotativo, logout y perfil propio (`GET /auth/me`).
  - Access token JWT ES256 de 15 min y refresh token opaco rotativo (7 días) con detección de reutilización y rotación atómica (segura ante concurrencia).
  - Protección de login con bloqueo progresivo por email (HTTP 429 + `Retry-After`).
  - Claves públicas en `GET /.well-known/jwks.json`, con rotación por `kid`.
  - Administración: cambio de rol y habilitar/deshabilitar usuarios (con auditoría `audit_log` append-only y protección del último admin).
  - Bootstrap idempotente del primer `admin` por variables de entorno.
  - Identity **valida el JWT por sí mismo** en sus endpoints protegidos (defensa en profundidad, ADR 010) y nunca confía en headers de identidad.
- **Evolución del `API Gateway`**:
  - Tabla declarativa de rutas (método + plantilla, política pública/roles, upstream). Ruta o método no registrado: 404/405 antes de autenticar.
  - Validación JWT local con JWKS cacheado: algoritmo fijado, tolerancia de reloj, cooldown ante `kid` desconocido y comportamiento definido con Identity caído.
  - Proxy genérico hacia Identity: elimina headers de identidad del cliente y hop-by-hop, límite de body, timeouts.
  - Middleware ASGI transversal: timer, `X-Request-ID` validado, `traceparent` W3C, auth/RBAC (`auth_ms`) y exactamente un registro JSON sanitizado por request (incluso `ABORTED`).
  - `GET /health` reporta Identity como componente informativo (no provoca 503).
- **Refactor previo**: renombrar paquetes a `gateway_app` / `identity_app` (el nombre `app` y `main.py` colisionan entre servicios) y reorganizar tests por servicio.
- **Calidad y contratos**: contrato OpenAPI contract-first, pruebas TDD (unitarias con fakes, integración con PostgreSQL, E2E Gateway→Identity), `import-linter` para hexagonal, colección Bruno, CI y Sonar actualizados y ADR 010/005 actualizados.

## Supuestos y decisiones de negocio (confirmadas)

- El autoregistro como `event_owner` está permitido; `admin` solo por seed o por otro admin. Es un supuesto documentado, a confirmar con la cátedra.
- Bloqueo progresivo de login incluido en este change (sin Redis, contador en BD).
- `/health` del Gateway no depende de Identity para el código HTTP.

## Desvíos explícitos respecto de ADR (se registran en ADR 010/005)

- ADR 010: roles en minúscula (`admin`, `event_owner`, `client`) en lugar de `ADMIN/EVENT_OWNER/CUSTOMER`; audiencia única `ticketera-api` para tokens de usuario (sin tokens servicio-a-servicio); **MFA para admins y lista de revocación por evento quedan diferidos**.
- ADR 005: se adoptan `traceparent`, `route`, `outcome`, `service` y timestamp ISO 8601; el campo `path` se mantiene además de `route` por requerimiento del enunciado. La auditoría append-only se aplica solo en Identity en este change.

## Capabilities

### New Capabilities
- `identity-auth`: registro, login con bloqueo progresivo, JWT ES256, refresh rotativo, logout, perfil, JWKS, administración de roles/estado, bootstrap de admin, auditoría y formato de errores.
- `gateway-rbac`: validación JWT stateless, tabla declarativa de rutas con denegación por defecto, RBAC y proxy hacia Identity.
- `gateway-http-logging`: middleware transversal con identificadores de correlación y una bitácora JSON sanitizada por request.

### Modified Capabilities
- `gateway-health`: se agrega el estado informativo de Identity sin cambiar los requisitos existentes.

## Impact

- **Bounded Contexts**: `Identity` (nuevo, esquema `identity`) y borde `API Gateway`.
- **Código existente**: renombre `app`→`gateway_app`, `main.py` movido, `test_health.py` adaptado, `pyproject.toml`, `Dockerfile` del Gateway, workflow `pr-pipeline.yml`.
- **Infraestructura**: `docker-compose.yml` (servicio `identity` sin puerto publicado al host), `.env.example`, roles de BD por servicio.
- **Dependencias**: `pyjwt[crypto]`, `argon2-cffi`, `sqlmodel`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `httpx`, `import-linter`, `openapi-spec-validator`.
- **Coordinación con `02-catalog-events`**: ese change reutiliza la tabla de rutas y los helpers de test de tokens; ambos archivos compartidos (`docker-compose.yml`, tabla de rutas, `tests/`) deben mergearse primero desde este change.
- **ADRs**: actualizar [ADR 010](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/010-Autenticaci%C3%B3n%20y%20autorizaci%C3%B3n.md) y [ADR 005](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/005-Observabilidad,%20bit%C3%A1cora%20de%20solicitudes%20HTTP%20y%20auditor%C3%ADa.md); respeta [ADR 001](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/001-Arquitectura%20base%20de%20microservicios.md).

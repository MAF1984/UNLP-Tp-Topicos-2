# Proposal: 01-auth-gateway

## Why

La plataforma de ticketera virtual atiende tres perfiles con permisos estrictamente diferenciados (`admin`, `event_owner` y `client`) y requiere trazabilidad completa de cada solicitud HTTP desde el borde. Antes de habilitar el catálogo de eventos o las compras de tickets de la Etapa I, es indispensable contar con un `Identity Service` desacoplado y un `API Gateway` capaz de autenticar de forma stateless, aplicar control de acceso basado en roles (RBAC) y registrar una bitácora HTTP estructurada con tiempos de respuesta y trazabilidad distribuida.

## What Changes

- **Nuevo microservicio `Identity Service` (`src/backend/identity/`)**:
  - Implementado bajo Arquitectura Hexagonal sobre el esquema aislado `identity` en PostgreSQL (sin acceso cruzado con otros esquemas).
  - Registro de usuarios con contraseñas hasheadas mediante Argon2id y asignación de rol (`admin`, `event_owner`, `client`).
  - Inicio de sesión (`POST /auth/login`) emitiendo access tokens JWT stateless firmados asimétricamente (RS256/ES256, vida corta de 15 minutos, claims `sub`, `role`, `iss`, `aud`, `exp`, `jti`, `kid`) y refresh tokens opacos rotativos almacenados hasheados.
  - Endpoint de refresco de sesión (`POST /auth/refresh`) con rotación de un solo uso y revocación de familia ante reutilización.
  - Exposición de claves públicas en `GET /.well-known/jwks.json` para verificación local stateless desde el Gateway y futuros microservicios.
  - Endpoint administrativo de gestión/consulta de perfil propio (`GET /auth/me`) y administración de roles (`PATCH /admin/users/{id}/role`) con registro en tabla `audit_log` append-only.
- **Evolución del `API Gateway` (`src/backend/gateway/`)**:
  - Validación local stateless de JWT mediante claves JWKS cacheadas en memoria (sin llamadas síncronas a Identity por cada request).
  - Control de acceso basado en roles (RBAC) por ruta con denegación por defecto (`401 Unauthorized` ante token ausente/inválido/expirado y `403 Forbidden` ante rol insuficiente).
  - Enrutamiento HTTP (proxy inverso) desde el Gateway hacia `Identity Service` propagando `X-Request-ID`.
  - Evolución del middleware transversal obligatorio de observabilidad para: iniciar timer (`perf_counter`), validar autenticación, generar/propagar `X-Request-ID` y emitir bitácora JSON estructurada con `timestamp`, `request_id`, `user_id`, `method`, `path`, `status_code`, `duration_ms` (y `auth_ms`), sanitizando encabezados y secretos.
- **Infraestructura, Contratos y Pruebas**:
  - Incorporación del servicio `identity` en `docker-compose.yml` con migraciones Alembic sobre el esquema `identity`.
  - Colección Bruno versionada en Git (`bruno/01-auth-gateway/`) cubriendo registro, login, refresh, rutas protegidas por rol y casos de error (`401`/`403`/`409`/`422`).
  - Suite completa de pruebas TDD con `pytest` (unitarias de dominio, integración y contrato HTTP).

## Capabilities

### New Capabilities
- `identity-auth`: Registro de usuarios, autenticación por credenciales seguras (Argon2id), emisión de access tokens JWT stateless con roles (`admin`, `event_owner`, `client`), rotación de refresh tokens y publicación de claves JWKS.
- `gateway-rbac`: Validación stateless de JWT en el API Gateway, autorización RBAC por ruta con denegación por defecto y enrutamiento hacia servicios internos propagando identidad y correlación.
- `gateway-http-logging`: Bitácora HTTP transversal obligatoria en el API Gateway que mide duración desde el ingreso, identifica al usuario autenticado, propaga `X-Request-ID` y emite registros JSON estructurados y sanitizados ante cualquier resultado.

### Modified Capabilities
*(Ninguna — `gateway-health` mantiene intactos sus requerimientos públicos y sigue operando sobre el middleware actualizado.)*

## Impact

- **Bounded Contexts afectados**: `Identity` (nuevo servicio en `src/backend/identity/`, esquema PostgreSQL `identity`) y borde `API Gateway` (`src/backend/gateway/`).
- **Infraestructura**: Actualización de `docker-compose.yml`, `.env.example`, `pyproject.toml` y pipeline CI para construir y testear `identity` y `gateway`.
- **Dependencias**: Incorporación de librerías de criptografía/JWT (`pyjwt[crypto]`), hashing (`argon2-cffi` / `pwdlib`), ORM/migraciones (`sqlmodel`, `sqlalchemy[asyncio]`, `alembic`) y cliente HTTP asíncrono (`httpx`) para el proxy del Gateway.
- **ADRs vinculados**: Implementa [ADR 001](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/001-Arquitectura%20base%20de%20microservicios.md), [ADR 005](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/005-Observabilidad,%20bit%C3%A1cora%20de%20solicitudes%20HTTP%20y%20auditor%C3%ADa.md) y [ADR 010](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/010-Autenticaci%C3%B3n%20y%20autorizaci%C3%B3n.md). No introduce decisiones estructurales contradictorias con los ADRs existentes; formaliza la estandarización de nombres de rol en minúsculas (`admin`, `event_owner`, `client`) alineados con las Historias de Usuario.

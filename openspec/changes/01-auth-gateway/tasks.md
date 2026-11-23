# Tasks: 01-auth-gateway

## 1. Infraestructura y Scaffolding del Identity Service

- [ ] 1.1 Crear la estructura hexagonal de `src/backend/identity/` (`domain/`, `application/`, `infrastructure/`), su `Dockerfile`, `requirements.txt` (`fastapi`, `uvicorn`, `sqlmodel`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pyjwt[crypto]`, `argon2-cffi`, `pydantic[email]`) y actualizar `docker-compose.yml` y `.env.example` agregando el servicio `identity` en el puerto `8001`. Verificar con `docker compose config`.
- [ ] 1.2 Configurar Alembic en `src/backend/identity/alembic/` y crear la migración inicial para el esquema aislado `identity` con las tablas `users`, `refresh_tokens` y `audit_log`. Verificar aplicando la migración y comprobando las tablas en el esquema `identity`.

## 2. Identity Service: Registro, Login, Refresh y JWKS (TDD)

- [ ] 2.1 Escribir primero los tests unitarios y de integración en rojo en `src/backend/tests/test_identity_auth.py` cubriendo: registro exitoso (`201`), email duplicado (`409`), rol `admin` rechazado en registro público (`403`), datos inválidos (`422`), login válido con claims JWT (`200`), credenciales inválidas (`401`), rotación de refresh token (`200`), revocación de familia por reutilización (`401`), consulta `GET /.well-known/jwks.json` (`200`) y cambio de rol por admin con registro en `audit_log` (`200`). Verificar que `pytest` falle inicialmente (rojo).
- [ ] 2.2 Implementar el dominio puro (`entities.py`, `exceptions.py`) y los puertos/casos de uso (`ports.py`, `auth_service.py`) de `Identity Service` sin imports de FastAPI ni SQLAlchemy/SQLModel. Verificar con tests unitarios de dominio en verde.
- [ ] 2.3 Implementar los adaptadores de infraestructura (`argon2_hasher.py`, `jwt_issuer.py` con firma ES256 y JWKS, repositorios PostgreSQL en esquema `identity` y rutas FastAPI `/auth/*`, `/.well-known/jwks.json`, `/admin/users/{id}/role`). Verificar que todos los tests de `test_identity_auth.py` pasen en verde.

## 3. API Gateway: Validación JWT Stateless, RBAC y Proxy (TDD)

- [ ] 3.1 Escribir primero los tests en rojo en `src/backend/tests/test_gateway_rbac.py` cubriendo: acceso a rutas públicas sin token (`200`), rechazo por token ausente/expirado/firma inválida/audiencia incorrecta (`401`), rechazo por rol insuficiente (`403 FORBIDDEN_ROLE`), acceso autorizado por rol (`200`), validación stateless con caché JWKS (sin llamar a Identity) y manejo de Identity caído (`503`/`504`). Verificar que `pytest` falle inicialmente (rojo).
- [ ] 3.2 Implementar el dominio de autorización (`auth_models.py`), el servicio `RBACService` (denegación por defecto), el adaptador `JWKSVerifier` (caché en memoria con refresco por `kid`) y el proxy HTTP asíncrono `IdentityProxy` en `src/backend/gateway/`. Verificar que todos los tests de `test_gateway_rbac.py` pasen en verde.

## 4. API Gateway: Middleware Transversal de Bitácora HTTP Sanitizada (TDD)

- [ ] 4.1 Escribir primero los tests en rojo en `src/backend/tests/test_gateway_logging.py` verificando: emisión de bitácora JSON con `timestamp`, `request_id`, `user_id`, `method`, `path`, `status_code`, `duration_ms` en respuestas `200`, `401`, `403` y `500`, propagación de `X-Request-ID`, y ausencia total de tokens Bearer o contraseñas en la salida del logger. Verificar que `pytest` falle inicialmente (rojo).
- [ ] 4.2 Evolucionar `RequestLoggingMiddleware` en `src/backend/gateway/app/infrastructure/api/middlewares/request_logging.py` para ejecutar en orden: timer (`perf_counter`) -> `X-Request-ID` -> autenticación/RBAC (`auth_ms`, `user_id`) -> handler -> log JSON estructurado y sanitizado. Verificar que `test_gateway_logging.py` y `test_health.py` pasen en verde.

## 5. Colección Bruno y Verificación Integral

- [ ] 5.1 Crear la colección Bruno versionada en `bruno/01-auth-gateway/` (`bruno.json`, entornos y requests `.bru` para health, register, login, refresh, me, jwks, cambio de rol y casos 401/403). Verificar que todos los archivos `.bru` tengan sintaxis válida y variables de entorno configuradas.
- [ ] 5.2 Ejecutar auditoría de Arquitectura Hexagonal (sin imports de frameworks en `domain/`), `ruff check .` y la suite completa de `pytest` dentro de Docker (`docker compose exec` / `pytest`) asegurando 100% en verde.

## Workflow follow-up

- Revisar manualmente `proposal.md`, `specs/`, `design.md` y `tasks.md` antes de iniciar `apply`.
- Al finalizar todas las tareas en verde, archivar el change con `openspec archive 01-auth-gateway --yes` y abrir el PR hacia `Development`.

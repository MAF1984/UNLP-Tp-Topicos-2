# Tasks: 01-auth-gateway

## 1. Refactor previo y base de pruebas

- [ ] 1.1 Renombrar `src/backend/gateway/app` a `gateway_app` (incluyendo `main.py` dentro del paquete), mover tests a `src/backend/tests/gateway/`, y actualizar imports, `Dockerfile` (`gateway_app.main:app`), `pyproject.toml` (`pythonpath`) y `docker-compose.yml`. Verificar que `ruff check .` y `pytest` (los 3 tests de `test_health` actuales) sigan en verde.
- [ ] 1.2 Agregar `import-linter` con contratos: `domain` sin imports de frameworks (`fastapi`, `starlette`, `sqlalchemy`, `sqlmodel`, `httpx`, `jwt`, `argon2`) y `application` sin importar `infrastructure`, para `gateway_app` e `identity_app`. Verificar con `lint-imports` en verde y fallando ante una violación temporal.
- [ ] 1.3 Crear `src/backend/tests/shared/jwt_factory.py` (par ES256 de prueba y minteo de tokens con overrides de `exp`, `aud`, `iss`, `kid`, `alg`) y los `conftest.py` por servicio. Verificar con un test unitario del factory (token válido se decodifica; overrides producen tokens inválidos).
- [ ] 1.4 Actualizar `.github/workflows/pr-pipeline.yml` (instalar requirements de ambos servicios, `pytest --cov` sobre ambos, variables de entorno, `REQUIRE_INTEGRATION=1`, paso de `lint-imports`) y `sonar-project.properties`. Verificar YAML válido con `python -c "import yaml; yaml.safe_load(open(...))"` y pipeline verde en el PR.

## 2. Contrato y scaffolding de Identity

- [ ] 2.1 Escribir el contrato `docs/api/identity.openapi.yaml` (endpoints públicos y admin, esquemas, formato de error, códigos 200/201/204/401/403/404/409/422/429). Verificar con `openapi-spec-validator`.
- [ ] 2.2 Crear el scaffolding hexagonal de `src/backend/identity/identity_app/`, `requirements.txt` y `Dockerfile` (con `curl` para healthcheck, comando `alembic upgrade head && uvicorn`), servicio `identity` en `docker-compose.yml` con `expose: 8001` (sin publicar al host) y `.env.example` documentando `JWT_*`, `BOOTSTRAP_ADMIN_*`, `DATABASE_URL`, `DATABASE_MIGRATION_URL`, `IDENTITY_SERVICE_URL`, `LOGIN_LOCK_*`. Verificar con `docker compose config`.
- [ ] 2.3 Configurar Alembic asíncrono y la migración inicial: `CREATE SCHEMA IF NOT EXISTS identity`, tablas `users`, `refresh_tokens` y `audit_log`, rol `identity_svc` (CRUD en `users` y `refresh_tokens`, solo INSERT en `audit_log`). Verificar con un test de integración que `upgrade head` funciona sobre BD vacía y que UPDATE y DELETE sobre `audit_log` fallan con `identity_svc`.

## 3. Identity: dominio y casos de uso (TDD)

- [ ] 3.1 Escribir primero tests unitarios en rojo (fakes de puertos) para: registro (normalización de email, política de contraseña, roles permitidos, `admin` prohibido), login (hash dummy, bloqueo 5 fallos con duplicación hasta 15 min, reinicio por éxito, usuario deshabilitado), claims del token, refresh (rotación, reutilización, expirado, usuario deshabilitado, relectura de rol), logout idempotente, `me`, cambio de rol (404, 422, último admin) y cambio de estado con revocación de familias. Verificar que `pytest` falle.
- [ ] 3.2 Escribir test en rojo del bootstrap de admin (crea uno, no duplica en reinicio, advierte sin variables) e implementar el dominio y los casos de uso (`entities`, `exceptions`, `ports`, `auth_service`, `admin_service`, `bootstrap`) sin imports de frameworks. Verificar tests unitarios en verde y `lint-imports`.

## 4. Identity: adaptadores y API (TDD)

- [ ] 4.1 Escribir primero tests de integración/API en rojo contra PostgreSQL: todos los escenarios de `identity-auth` incluyendo 10 canjes concurrentes del mismo refresh (1 éxito), `Retry-After` en 429, `Cache-Control` del JWKS, rotación con clave previa, Identity rechazando acceso directo sin token / con rol insuficiente / con `X-User-Role` falsificado, formato de error estable y auditoría en la misma transacción. Verificar que fallen.
- [ ] 4.2 Implementar los adaptadores (Argon2 en threadpool, emisor y verificador ES256 con carga de claves y falla al iniciar sin clave, repositorios PostgreSQL con `UPDATE ... RETURNING` atómico, rutas `/auth/*`, `/.well-known/jwks.json`, `/admin/users/{id}/{role|status}`, dependencia `require_role`, manejadores de error, lifespan con seed). Verificar que los tests de 4.1 pasen en verde.
- [ ] 4.3 Agregar el test de contrato que compara `app.openapi()` con `docs/api/identity.openapi.yaml` (rutas, métodos y códigos). Verificar en verde.

## 5. Gateway: rutas, JWT, RBAC y proxy (TDD)

- [ ] 5.1 Escribir primero tests en rojo para: matching de la tabla de rutas (404 antes de autenticar, 405, plantillas con `{id}`, barra final), validación JWT (`alg=none` y HS256 rechazados, `exp` con leeway de 30 s, `aud`/`iss` erróneos, `kid` desconocido con cooldown, caché fría con Identity caído 503, caché vigente con Identity caído OK), `Authorization` inválido ignorado en ruta pública, RBAC (403 `FORBIDDEN_ROLE`), `/admin/ping`, y proxy (elimina `X-User-*` y hop-by-hop, propaga headers de correlación, 413, 503, 504 y pasa los errores de Identity sin alterar). Verificar que fallen.
- [ ] 5.2 Implementar `route_policy.py`, `RBACService`, `JWKSVerifier` (caché 10 min, cooldown 30 s, stale-if-error), `IdentityProxy` genérico, `route_table.py` y rutas locales (`/admin/ping`). Documentar en `src/backend/gateway/README.md` cómo registrar rutas y upstreams. Verificar tests de 5.1 en verde.
- [ ] 5.3 Escribir primero tests en rojo para health (Identity caído con infraestructura sana da 200 `degraded`; crítico caído da 503; todo sano da 200 `healthy`), luego agregar `check_identity` al puerto y adaptador, y actualizar los mocks de `test_health`. Verificar en verde.

## 6. Gateway: middleware de observabilidad (TDD)

- [ ] 6.1 Escribir primero tests en rojo para: un único registro con todos los campos (`timestamp` ISO, `service`, `request_id`, `trace_id`, `user_id`, `role`, `method`, `path`, `route`, `status_code`, `duration_ms`, `auth_ms`, `outcome`) en 200, 401, 403, 404, 405, 413, 500, 503 y 504; `ABORTED` por desconexión; excepción no controlada sin traza; validación y regeneración de `X-Request-ID`; propagación de `traceparent`; `duration_ms >= auth_ms`; y escaneo de los logs capturados sin contraseñas, JWT, `Bearer`, `Authorization` ni query string. Verificar que fallen.
- [ ] 6.2 Reemplazar `RequestLoggingMiddleware` por un middleware ASGI puro que integre correlación, resolución de ruta, autenticación/RBAC y registro final con lista blanca. Verificar tests de 6.1 y los de health en verde.

## 7. E2E, Bruno, ADR y cierre

- [ ] 7.1 Escribir y ejecutar tests E2E en proceso (Gateway con `IdentityProxy` sobre `httpx.ASGITransport` hacia Identity con PostgreSQL): bootstrap admin, register, login, `me`, refresh, cambio de rol por admin, 403 de cliente y propagación de `X-Request-ID` de punta a punta. Verificar en verde.
- [ ] 7.2 Crear la colección Bruno `bruno/01-auth-gateway/` (`bruno.json`, entorno `local`, requests con scripts que encadenan tokens, casos 401/403/409/422/429). Verificar con `bru run --env local` contra `docker compose up` y adjuntar la salida al PR.
- [ ] 7.3 Actualizar [ADR 010](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/010-Autenticaci%C3%B3n%20y%20autorizaci%C3%B3n.md) y [ADR 005](file:///c:/Users/MAF/repos/UNLP-Tp-Topicos-2/docs/adr/005-Observabilidad,%20bit%C3%A1cora%20de%20solicitudes%20HTTP%20y%20auditor%C3%ADa.md) con roles en minúscula, audiencia única, ES256, bloqueo progresivo, lo diferido (MFA, revocación por evento, tokens servicio-a-servicio) y los campos finales de la bitácora. Verificar revisando el diff y que los enlaces siguen válidos.
- [ ] 7.4 Verificación final: `ruff check .`, `lint-imports`, `pytest` completo con integración, `docker compose up -d` con `GET /health` y flujo de Bruno, y `openspec validate 01-auth-gateway --strict`. Verificar todo en verde.

## Workflow follow-up

- Revisar los artefactos con tu compañero antes de iniciar `apply` y confirmar con la cátedra el supuesto de autoregistro de `event_owner`.
- Avisar al responsable de `02-catalog-events` que `route_table.py`, `docker-compose.yml` y `tests/shared/` salen de este change.
- Al terminar, archivar con `openspec archive 01-auth-gateway --yes` y abrir el PR a `Development`.

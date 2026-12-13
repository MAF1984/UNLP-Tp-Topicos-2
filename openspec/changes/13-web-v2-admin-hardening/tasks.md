# Tasks — `13-web-v2-admin-hardening`

## 1. ADR 015 (arquitectura)

- [ ] 1.1 Redactar `docs/adr/015-Hardening de seguridad y panel admin de ByteTicket Web.md` (estado `Aceptado`) documentando únicamente las decisiones arquitectónicas de este cambio: CSRF sin dependencias externas y sin bypass en producción, lock distribuido en Redis con liberación atómica + Gunicorn multi-worker, habilitación del rol `admin` con panel `/admin` e incorporación de `src/frontend/web_app` a SonarCloud con cobertura en CI.

## 2. Protección CSRF y cabeceras de seguridad HTTP (TDD)

- [ ] 2.1 Escribir los tests en `src/frontend/tests/test_csrf.py` cubriendo: mutaciones `POST`, `PUT`, `PATCH` y `DELETE` sin token o con token adulterado rechazadas con HTTP `403 CSRF_INVALID` sin invocar al Gateway; formularios válidos con `csrf_token`; peticiones HTMX con cabecera `X-CSRF-Token`; rotación del token CSRF al iniciar y cerrar sesión (invalidando el token previo); y presencia de cabeceras de seguridad (`X-Content-Type-Options: nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`).
- [ ] 2.2 Agregar en `src/frontend/tests/conftest.py` el helper/wrapper de cliente de pruebas que inyecta automáticamente el token CSRF real de la sesión en tests heredados (sin ningún flag `CSRF_ENABLED` de bypass), permitiendo desactivarlo explícitamente en `test_csrf.py`.
- [ ] 2.3 Implementar `src/frontend/web_app/csrf.py`, registrar el hook `before_request` y el `context_processor` en `src/frontend/web_app/__init__.py`, invocar la rotación de token CSRF en login/logout (`web_app/blueprints/auth.py`), inyectar `{{ csrf_input() }}` en todos los formularios HTML y `hx-headers` en `templates/base.html`, y emitir las cabeceras de seguridad en `src/frontend/web_app/observability.py`.

## 3. Lock distribuido en Redis y runtime multi-worker (TDD)

- [ ] 3.1 Ampliar `src/frontend/tests/test_token_refresh.py` con tests unitarios (`fakeredis`) que verifiquen: concurrencia entre dos instancias independientes de `TokenManager` compartiendo Redis (1 sola llamada a `POST /auth/refresh`), TTL del lock estrictamente mayor a `GATEWAY_TIMEOUT_S`, liberación atómica que no elimina un lock cuyo dueño ya cambió, y fallo seguro HTTP `503` al agotar `lock_wait_s` sin invocar `POST /auth/refresh`.
- [ ] 3.2 Agregar un test de integración contra Redis real (`REQUIRE_INTEGRATION` / Redis disponible) verificando exclusión mutua multi-instancia y liberación atómica `WATCH / GET / MULTI / DELETE / EXEC`.
- [ ] 3.3 Reemplazar `_SidLock` en memoria por el lock distribuido en Redis en `src/frontend/web_app/session_store.py` (con `lock_ttl_s = max(15, ceil(gateway_timeout_s) + 5)` y `lock_wait_s` en `web_app/config.py`) y actualizar `src/frontend/Dockerfile` para ejecutar Gunicorn con múltiples workers (`WEB_WORKERS:-2`).

## 4. Cliente Gateway y Panel de Administración `/admin` (TDD)

- [ ] 4.1 Escribir tests de contrato del cliente Gateway (`src/frontend/tests/test_gateway_client.py` / `test_errors.py`) verificando `approve_refund`, `reject_refund`, `update_user_role`, `update_user_status(user_id, is_active: bool)` (payload `{"is_active": ...}`) y los mensajes en español de `USER_NOT_FOUND`, `LAST_ADMIN_PROTECTED` y `REFUND_INVALID_STATE`.
- [ ] 4.2 Actualizar `src/frontend/tests/test_auth.py` (caso de login de un `admin` que antes exigía rechazo `403`, ahora debe crear sesión `admin`, redirigir a `/admin` y mostrar "Administrador" / "Administración") y escribir la suite completa `src/frontend/tests/test_admin.py` (RBAC anónimo → login, `client`/`event_owner` → `403`, listado/filtro/paginación de devoluciones, aprobar, rechazar, validación de motivo vacío, manejo de `409 REFUND_INVALID_STATE`, atajo `?user_id=` hacia el formulario de usuarios, cambio de rol, cambio de estado `is_active`, manejo de `409 LAST_ADMIN_PROTECTED` y `404 USER_NOT_FOUND`, UUID inválido y rechazo sin CSRF).
- [ ] 4.3 Implementar los métodos administrativos en `web_app/ports.py`, `web_app/gateway_client.py`, `src/frontend/tests/fakes.py` y los mensajes faltantes en `web_app/errors.py`.
- [ ] 4.4 Habilitar el rol `admin` en `web_app/blueprints/auth.py`, reemplazar el condicional binario de rol en `web_app/templates/base.html` por `ROLE_LABELS` + enlace "Administración", e implementar `web_app/blueprints/admin.py` y `web_app/templates/admin.html` (registrando el blueprint en `web_app/__init__.py`).

## 5. Auditoría de calidad, SonarCloud y cobertura en CI

- [ ] 5.1 Auditar `src/frontend/web_app/` (complejidad cognitiva ≤ 15, cero literales duplicados críticos, reglas HTML/accesibilidad, `ruff check`, `lint-imports`) y refactorizar cualquier deuda preexistente antes de activar SonarCloud sobre el frontend.
- [ ] 5.2 Verificar localmente la generación de `coverage-frontend.xml` ejecutando pytest del frontend desde la raíz del repo y confirmar que las rutas internas del XML apunten a `src/frontend/web_app/...` con cobertura ≥ 85 %.
- [ ] 5.3 Actualizar `sonar-project.properties` (acotar `sonar.sources` a `src/frontend/web_app`, retirar `src/frontend/**` de `sonar.exclusions`, excluir `src/frontend/tests/**` y `src/frontend/scripts/**`, agregar `coverage-frontend.xml` en `sonar.python.coverage.reportPaths`) y actualizar `.github/workflows/pr-pipeline.yml` para generar y subir ambos reportes (`coverage.xml` y `coverage-frontend.xml`).

## 6. Verificación integral y documentación

- [ ] 6.1 Ejecutar la suite completa (Ruff, `import-linter`, contratos OpenAPI, suite backend completa y suite frontend completa con cobertura) y verificar manualmente el stack Docker con `web` corriendo con 2 workers, probando CSRF y el panel `/admin`.
- [ ] 6.2 Actualizar `src/frontend/README.md`, `README.md` y `docs/bitacora.md` reflejando el ADR 015, el panel `/admin`, el runtime multi-worker y la incorporación del frontend a SonarCloud.

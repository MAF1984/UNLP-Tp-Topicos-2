# Proposal

## Why

La demo web de ByteTicket (`04-web`) cumplió el objetivo de la Etapa I dejando cuatro deudas técnicas explícitas para la Etapa III: falta de protección CSRF, un lock de renovación de tokens en memoria (`threading.Lock`) que obliga a correr con un único worker de Gunicorn, bloqueo del inicio de sesión para el rol `admin` (impidiendo operar las devoluciones de `11-refunds-saga` y la gestión de usuarios desde la web) y exclusión completa de `src/frontend/**` en SonarCloud. Resolver este endurecimiento en un cambio acotado y enfocado cierra el alcance comprometido de la Etapa III y deja la plataforma segura y medida antes de encarar el rediseño visual/funcional en un cambio posterior independiente (`16-web-experience-v2`).

## What Changes

- **Nuevo ADR 015** (`docs/adr/015-Hardening de seguridad y panel admin de ByteTicket Web.md`): documento estrictamente arquitectónico que formaliza la protección CSRF sin dependencias externas, el lock distribuido en Redis para rotación de *refresh tokens* multi-worker, la habilitación del rol `admin` con panel `/admin` y la incorporación de `src/frontend/web_app` a SonarCloud con cobertura en CI. (Número libre inmediato tras el ADR 014.)
- **Protección CSRF y cabeceras de seguridad HTTP:**
  - Token CSRF criptográficamente seguro por sesión de servidor, validado en tiempo constante en **toda mutación HTTP** (`POST`, `PUT`, `PATCH`, `DELETE`), aceptado mediante campo oculto `csrf_token` o cabecera `X-CSRF-Token` (HTMX), respondiendo HTTP `403` (`CSRF_INVALID`) sin invocar al Gateway ante ausencia o invalidez.
  - Rotación explícita del token CSRF al iniciar y cerrar sesión.
  - Cabeceras de seguridad estándar en respuestas web (`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY` y `Content-Security-Policy: frame-ancestors 'none'`).
  - Sin banderas de desactivación (`CSRF_ENABLED`) en el código productivo: la suite de tests inyecta el token real mediante un helper de cliente en `conftest.py`.
- **Lock distribuido en Redis y runtime multi-worker:**
  - Reemplazo del lock en memoria por un lock distribuido en Redis (`SET key owner NX EX ttl`, con `ttl` estrictamente mayor al timeout del Gateway) y liberación atómica verificando pertenencia (`WATCH / GET / MULTI / DELETE / EXEC`), devolviendo HTTP `503` si no puede adquirirse dentro del tiempo límite.
  - Actualización de `src/frontend/Dockerfile` para ejecutar Gunicorn con múltiples workers (`--workers 2`, configurable vía `WEB_WORKERS`).
- **Panel de Administración (`/admin`) y soporte de rol `admin`:**
  - **BREAKING (comportamiento demo E1):** el login en ByteTicket Web pasa a aceptar el rol `admin` (redirigiendo a `/admin` y mostrando la etiqueta "Administrador" y el enlace "Administración" en el encabezado) en lugar de rechazarlo con `403`. El registro público continúa restringido a `client` y `event_owner`.
  - Gestión administrativa de **devoluciones** (`GET /refunds`, `POST /refunds/{refund_id}/approve`, `POST /refunds/{refund_id}/reject`) con filtro por estado (por defecto `REQUESTED`), paginación, manejo de conflicto `409 REFUND_INVALID_STATE` y atajo por fila para precargar el `user_id` en el formulario de usuarios.
  - Gestión administrativa de **usuarios** (`PATCH /admin/users/{user_id}/role` y `PATCH /admin/users/{user_id}/status` con `{"is_active": bool}`) por UUID, traduciendo `404 USER_NOT_FOUND`, `409 LAST_ADMIN_PROTECTED` y `422 VALIDATION_ERROR` a mensajes claros en español.
- **Incorporación de `src/frontend/web_app` a SonarCloud y cobertura en CI:**
  - Retiro de `src/frontend/**` de `sonar.exclusions` en `sonar-project.properties` (acotando el análisis a `src/frontend/web_app` y excluyendo `src/frontend/tests/**` y `src/frontend/scripts/**`).
  - Generación de `coverage-frontend.xml` con rutas relativas a la raíz del repositorio (`src/frontend/web_app/...`) en `.github/workflows/pr-pipeline.yml`, subida junto con `coverage.xml` y registro en `sonar.python.coverage.reportPaths`.

### Fuera de alcance (diferido)
- Rediseño visual inspirado en `ticketya.app`, búsqueda multicriterio FTS (`GET /events/search`), mapa visual con disponibilidad real (`GET /events/{id}/availability?include=seats`), `Mis tickets` persistente (`GET /orders`) y flujo web de sala de espera virtual: se abordarán en el change sucesor **`16-web-experience-v2`** una vez mergeado `13-web-v2-admin-hardening`.
- Generación de códigos QR en entradas digitales: descartada por no estar requerida.
- Cambios en microservicios del backend (`src/backend/`) o contratos OpenAPI existentes.

## Capabilities

### New Capabilities
- `web-security-hardening`: protección CSRF por sesión en todas las mutaciones HTTP con rotación en login/logout, cabeceras de seguridad estándar, lock distribuido en Redis para renovación multi-worker de tokens y análisis estático con cobertura de `src/frontend/web_app` en SonarCloud.
- `web-admin-panel`: panel de administración en `/admin` exclusivo para el rol `admin`, con gestión de devoluciones (`/refunds`) y gestión de roles y estado activo de usuarios (`/admin/users`).

### Modified Capabilities
- `web-session-auth`: habilita el inicio de sesión del rol `admin` con navegación dedicada ("Administrador" / "Administración") y migra el lock de renovación del access token a un lock distribuido en Redis.
- `web-app-runtime`: habilita la ejecución multi-worker del servicio `web` en Docker (`--workers` ≥ 2 configurable) gracias al lock distribuido en Redis.
- `web-gateway-client`: incorpora las operaciones administrativas contra el Gateway (`approve_refund`, `reject_refund`, `update_user_role`, `update_user_status`) y mensajes en español para `USER_NOT_FOUND` y `LAST_ADMIN_PROTECTED`.

## Impact

- **Frontend (`src/frontend/`):** nuevos módulos `web_app/csrf.py` y `web_app/blueprints/admin.py`, plantilla `web_app/templates/admin.html`, actualización de `web_app/__init__.py`, `config.py`, `session_store.py`, `ports.py`, `gateway_client.py`, `errors.py`, `observability.py`, `blueprints/auth.py`, `templates/base.html`, templates con formularios, `Dockerfile` y suite de tests (`conftest.py`, `test_csrf.py`, `test_token_refresh.py`, `test_admin.py`, `test_auth.py`, `test_gateway_client.py`).
- **Calidad y CI:** `sonar-project.properties` y `.github/workflows/pr-pipeline.yml`.
- **Documentación y ADRs:** nuevo `docs/adr/015-Hardening de seguridad y panel admin de ByteTicket Web.md`, `src/frontend/README.md`, `README.md` y `docs/bitacora.md`.
- **Backend:** sin cambios de código ni de contratos en microservicios (consume únicamente endpoints ya existentes en el API Gateway).

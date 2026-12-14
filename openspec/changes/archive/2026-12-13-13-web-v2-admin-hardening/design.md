# Design — `13-web-v2-admin-hardening`

## Context

ByteTicket Web (`src/frontend/web_app/`) nació en el change `04-web` (Etapa I) sobre Flask 3 + Jinja2 + HTMX + Pico CSS, con sesiones en Redis (DB 1, prefijo `byteticket:session:`) y un puerto hexagonal `GatewayPort` validado por `import-linter` (sin importar nunca paquetes del backend). El diseño de `04-web` dejó cuatro deudas técnicas explícitas para Etapa III:

1. Sin protección CSRF en formularios ni mutaciones HTMX.
2. Lock de renovación de access tokens en memoria (`_SidLock` con `threading.Lock` en `web_app/session_store.py`), lo que obligó a fijar `gunicorn --workers 1` en `src/frontend/Dockerfile` para evitar carreras de doble rotación de *refresh token* (ADR 010).
3. Login del rol `admin` bloqueado con `403` en `auth.py` y etiqueta de rol en `templates/base.html:29` asumiendo solo dos roles (`client` / `event_owner`), sin interfaz web para aprobar/rechazar devoluciones (`11-refunds-saga`) ni gestionar usuarios (`/admin/users/{id}/{role,status}`).
4. Exclusión completa de `src/frontend/**` en `sonar-project.properties` y ausencia de reporte de cobertura del frontend en `.github/workflows/pr-pipeline.yml`.

Este cambio resuelve estrictamente ese endurecimiento + panel administrativo + ADR 015. El rediseño visual inspirado en `ticketya.app` y las nuevas pantallas de catálogo/sala de espera quedan diferidos al change independiente `16-web-experience-v2` para mantener diffs revisables y foco arquitectónico.

## Goals / Non-Goals

**Goals:**
- Proteger **todas** las mutaciones HTTP (`POST`, `PUT`, `PATCH`, `DELETE`) con CSRF por sesión sin dependencias externas, rotando el token en login/logout y sin banderas de bypass (`CSRF_ENABLED`) en el código productivo.
- Emitir cabeceras de seguridad estándar (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Content-Security-Policy: frame-ancestors 'none'`).
- Reemplazar `_SidLock` en memoria por un **lock distribuido en Redis** con TTL superior al timeout del Gateway, liberación atómica verificando dueño y fallo seguro `503` ante timeout de espera, habilitando Gunicorn multi-worker (`--workers 2`, configurable vía `WEB_WORKERS`).
- Habilitar el rol `admin` en el login, corregir la visualización de roles en `base.html` y construir el **Panel de Administración (`/admin`)** para gestionar devoluciones y usuarios.
- Retirar `src/frontend/**` de `sonar.exclusions`, generar `coverage-frontend.xml` con rutas relativas a la raíz (`src/frontend/web_app/...`) y aprobar el Quality Gate de SonarCloud (≥ 80 % cobertura, 0 bugs/vulnerabilidades).
- Formalizar estas decisiones arquitectónicas en el **ADR 015** (`docs/adr/015-Hardening de seguridad y panel admin de ByteTicket Web.md`).

**Non-Goals:**
- Modificar microservicios del backend (`src/backend/`) ni contratos OpenAPI existentes.
- Rediseñar visualmente la web (CSS v2 estilo `ticketya.app`), integrar `GET /events/search`, `GET /events/{id}/availability?include=seats`, `GET /orders` ni el flujo web de sala de espera virtual (diferidos a `16-web-experience-v2`).
- Agregar códigos QR en entradas digitales (descartado por no estar requerido).
- Instalar dependencias externas nuevas (`Flask-WTF`, `lupa`): todo se resuelve con la biblioteca estándar de Python y `redis` ya fijado en `requirements.lock`.

## Decisions

### D1. Protección CSRF propia sin dependencias externas y cabeceras de seguridad (`web_app/csrf.py`)
- **Generación:** `get_csrf_token()` lee `session.get("_csrf_token")`; si no existe, crea `secrets.token_urlsafe(32)` y lo guarda en la sesión de servidor.
  - *Trade-off explícito en vistas anónimas (`/login`, `/register`):* renderizar `csrf_input()` en un formulario anónimo crea una clave de sesión ligera en Redis DB 1 para conservar el token hasta el `POST`. Se acepta este trade-off porque las sesiones tienen TTL acotado (`PERMANENT_SESSION_LIFETIME`), la cookie usa `HttpOnly` + `SameSite=Lax`, y evita introducir un segundo mecanismo criptográfico paralelo (double-submit cookie) manteniendo una única fuente de verdad en servidor.
- **Validación:** un hook `before_request` intercepta **toda** solicitud con método en `{"POST", "PUT", "PATCH", "DELETE"}` (las rutas `GET`, `HEAD`, `OPTIONS` son seguras). Extrae el token recibido de `request.form.get("csrf_token")` o de la cabecera `request.headers.get("X-CSRF-Token")` y lo compara con `hmac.compare_digest(expected, provided)`.
- **Fallo seguro:** si no hay token esperado en sesión, si falta el provisto o si no coincide, responde inmediatamente HTTP `403` con plantilla de error, código `CSRF_INVALID` y `request_id`, sin invocar al API Gateway.
- **Rotación:** `rotate_csrf_token()` regenera `session["_csrf_token"] = secrets.token_urlsafe(32)` de forma explícita tanto al completar un login exitoso como al cerrar sesión (sumándose a la regeneración de `sid` en `auth.py`).
- **Exposición en templates y HTMX:** un `context_processor` expone `csrf_token` y `csrf_input` (`Markup('<input type="hidden" name="csrf_token" value="...">')`). Todos los `<form method="post">` incluyen `{{ csrf_input() }}`, y `<body>` en `base.html` agrega `hx-headers='{"X-CSRF-Token": "{{ csrf_token() }}"}'` para mutaciones HTMX.
- **Cero bypass en producción / estrategia de testing:** NO existe ninguna variable `CSRF_ENABLED` para apagar CSRF. En `src/frontend/tests/conftest.py`, se provee un helper/wrapper sobre `FlaskClient` que siembra/inyecta automáticamente el token CSRF real de la sesión del cliente de pruebas en `POST`/`PUT`/`PATCH`/`DELETE` (respetando llamadas que pasen un token explícito o desactiven la inyección desde el test), de modo que el 100 % de los tests heredados ejercitan el middleware real y `test_csrf.py` valida explícitamente ausencias, tokens adulterados, métodos `PUT`/`PATCH`/`DELETE`, HTMX y rotación.
- **Cabeceras de seguridad:** en `after_request` (`web_app/observability.py`), se añaden por defecto en todas las respuestas:
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `X-Frame-Options: DENY`
  - `Content-Security-Policy: frame-ancestors 'none'` (restringe framing sin bloquear el script inline existente de cuenta regresiva del hold).

### D2. Lock distribuido en Redis para renovación multi-worker (`web_app/session_store.py`)
- **Clave y parámetros:** reemplaza `_SidLock` (`threading.Lock`) por una clave Redis `f"{self._prefix}lock:{sid}"` en la misma base Redis de sesiones (DB 1).
  - **TTL del lock (`lock_ttl_s`):** debe ser **estrictamente mayor** que `GATEWAY_TIMEOUT_S` (por defecto `10.0` s) para que el lock nunca expire mientras un `POST /auth/refresh` lento sigue en vuelo. Se calcula como `max(15, int(math.ceil(gateway_timeout_s)) + 5)` (por defecto `15` s, configurable en `Config`).
  - **Espera máxima (`lock_wait_s`):** `12.0` s por defecto (intervalo de reintento corto `0.05` s con jitter mínimo).
- **Adquisición:** `redis.set(lock_key, owner_token, nx=True, ex=lock_ttl_s)` donde `owner_token = secrets.token_urlsafe(16)`.
- **Doble chequeo (double-checked locking):** una vez adquirido el lock, el worker vuelve a leer la sesión (`self.get(sid)`). Si otro worker ya renovó el access token y aún tiene margen suficiente, devuelve ese token sin invocar un segundo `POST /auth/refresh`.
- **Liberación atómica sin dependencia de Lua (`lupa`):** `fakeredis==2.41.0` instalado en `requirements.lock` no incluye el extra `lupa` para ejecutar scripts Lua (`EVAL`). Para mantener 100 % de atomicidad en Redis real y compatibilidad exacta en `fakeredis` sin agregar dependencias a `requirements.lock`, la liberación usa una transacción optimista Redis (`pipeline` con `WATCH lock_key` → `GET lock_key` → si coincide con `owner_token`, `MULTI` + `DELETE lock_key` + `EXEC`; ante `WatchError`, otro proceso modificó la clave y se aborta sin borrar).
- **Fallo seguro ante timeout de espera:** si el worker agota `lock_wait_s` sin adquirir el lock, lanza `SessionUnavailableError` (traducido a HTTP `503` con `request_id` por el handler ya existente en `web_app/__init__.py`) y **nunca** ejecuta `POST /auth/refresh` sin ser dueño del lock.
- **Verificación real y runtime multi-worker:**
  - Además de los tests unitarios con `fakeredis`, se agrega un test de integración que ejecuta contra Redis real (disponible en CI y Compose) verificando exclusión mutua entre dos instancias y liberación atómica.
  - `src/frontend/Dockerfile` reemplaza `--workers 1` por `sh -c 'exec gunicorn --workers "${WEB_WORKERS:-2}" --threads 4 --bind 0.0.0.0:8080 "web_app:create_app()"'`, ejercitando múltiples workers por defecto.

### D3. Panel de Administración (`/admin`) y soporte de rol `admin`
- **Login y navegación:**
  - `web_app/blueprints/auth.py` amplía `SUPPORTED_ROLES = frozenset({"client", "event_owner", "admin"})` manteniendo `REGISTRATION_ROLES = ("client", "event_owner")`. Tras login exitoso de un `admin` (sin parámetro `next` válido), redirige a `/admin`.
  - `web_app/templates/base.html` reemplaza el condicional binario `{{ "Cliente" if current_user.role == "client" else "Organizador" }}` por un diccionario `ROLE_LABELS = {"client": "Cliente", "event_owner": "Organizador", "admin": "Administrador"}` expuesto vía `context_processor`, y agrega el enlace "Administración" (`/admin`) visible solo cuando `current_user.role == "admin"`.
  - Se actualiza `src/frontend/tests/test_auth.py` (`test_login_de_un_admin_se_rechaza_sin_sesion_y_revoca_sus_tokens`) para reflejar el nuevo contrato de login `admin`.
- **Contratos contra el API Gateway (`ports.py`, `gateway_client.py`, `errors.py`):**
  - `approve_refund(refund_id: str, note: str | None = None)` → `POST /refunds/{refund_id}/approve` con `{"note": note}` si se provino nota.
  - `reject_refund(refund_id: str, reason: str)` → `POST /refunds/{refund_id}/reject` con `{"reason": reason}`.
  - `update_user_role(user_id: str, role: str)` → `PATCH /admin/users/{user_id}/role` con `{"role": role}`.
  - `update_user_status(user_id: str, is_active: bool)` → `PATCH /admin/users/{user_id}/status` con `{"is_active": is_active}` (ajustado exactamente a `UpdateStatusRequest` de `docs/api/identity.openapi.yaml`).
  - `web_app/errors.py` incorpora en `MESSAGES`:
    - `"USER_NOT_FOUND": "No encontramos ningún usuario con ese identificador."`
    - `"LAST_ADMIN_PROTECTED": "No se puede quitar el rol ni deshabilitar al último administrador activo."`
    - (ya existe `"REFUND_INVALID_STATE": "Esta devolución ya fue procesada."`).
- **Blueprint `web_app/blueprints/admin.py` y `templates/admin.html` (`@role_required("admin")`):**
  - `GET /admin`: consulta `GET /refunds` con filtro `status` (default `REQUESTED`, opciones: `REQUESTED`, `REFUND_IN_PROGRESS`, `COMPLETED`, `REJECTED`, `FAILED`, o `ALL` para listar todas) y paginación (`page`, `page_size`). Lee opcionalmente `?user_id=<uuid>` para precargar los formularios de gestión de usuarios.
  - Cada fila de devolución muestra `refund_id`, `order_id`, `user_id`, monto, estado, motivo, formularios CSRF de **Aprobar** (nota opcional) y **Rechazar** (motivo obligatorio validado localmente antes de llamar al Gateway) cuando `status == "REQUESTED"`, y un enlace **"Gestionar usuario"** hacia `/admin?user_id=<user_id>#usuarios` (resolviendo de forma práctica que Identity no expone un listado `GET /admin/users`).
  - `POST /admin/refunds/<refund_id>/approve` y `POST /admin/refunds/<refund_id>/reject`: validan UUID y motivo no vacío en rechazo; ante `409 REFUND_INVALID_STATE` muestran flash de aviso en español y redirigen a `/admin` sin error 500.
  - `POST /admin/users/role` y `POST /admin/users/status`: validan formato UUID y valores permitidos (`client`, `event_owner`, `admin`; booleano `active` / `inactive` → `is_active: True / False`) localmente antes de invocar al Gateway; muestran flash de éxito o error normalizado en español.

### D4. Incorporación de `src/frontend/web_app` a SonarCloud y cobertura en CI
- **Rutas de cobertura (punto crítico):** si `pytest --cov=web_app` corre con `working-directory: src/frontend`, los atributos `filename` dentro de `coverage-frontend.xml` quedan como `web_app/...` en lugar de `src/frontend/web_app/...`, provocando que SonarCloud ignore el reporte (0 % cobertura y fallo del Quality Gate).
  - **Solución:** en `.github/workflows/pr-pipeline.yml`, ejecutar los tests del frontend desde la raíz del repositorio con:
    ```bash
    PYTHONPATH=src/frontend pytest src/frontend/tests --cov=src/frontend/web_app --cov-report=xml:coverage-frontend.xml -q
    ```
    (o configurar `[tool.coverage.run] relative_files = true` y verificar que `<source>` + `filename` resuelvan a `src/frontend/web_app/...`), y actualizar `actions/upload-artifact@v4` para subir ambos reportes:
    ```yaml
    path: |
      coverage.xml
      coverage-frontend.xml
    ```
- **`sonar-project.properties`:**
  - Acotar `sonar.sources` reemplazando `src/frontend` por `src/frontend/web_app` (analizando Python y plantillas HTML del código productivo sin escanear tests ni scripts).
  - Retirar `src/frontend/**` de `sonar.exclusions` y añadir `src/frontend/tests/**, src/frontend/scripts/**`.
  - Actualizar `sonar.python.coverage.reportPaths=coverage.xml,coverage-frontend.xml`.
- **Orden seguro:** la auditoría de calidad sobre `src/frontend/web_app/` (complejidad cognitiva ≤ 15, literales duplicados, reglas HTML de Sonar como `lang`/accesibilidad y cobertura ≥ 85 %) se realiza **antes** de retirar `src/frontend/**` de `sonar.exclusions`.

### D5. Alcance del ADR 015
- `docs/adr/015-Hardening de seguridad y panel admin de ByteTicket Web.md` se mantiene estrictamente arquitectónico:
  1. CSRF custom en sesión de servidor vs. Flask-WTF / double-submit cookie.
  2. Lock distribuido en Redis (`SET NX EX` + `WATCH/MULTI/EXEC`) y habilitación de Gunicorn multi-worker.
  3. Habilitación del rol `admin` y panel `/admin` sobre el puerto hexagonal `GatewayPort`.
  4. Levantamiento de la exclusión de `src/frontend` en SonarCloud y cobertura dual en CI.
- No incluye decisiones de estética visual ni de features diferidas a `16-web-experience-v2`.

## Risks / Trade-offs

- **[Tests heredados sin `csrf_token`]** → Un wrapper limpio en `src/frontend/tests/conftest.py` inyecta el token real de la sesión en las mutaciones de tests heredados sin apagar el hook CSRF. Así el middleware corre en el 100 % de la suite y `test_csrf.py` desactiva el helper para probar el rechazo `403 CSRF_INVALID`.
- **[Creación de sesiones anónimas en Redis al visitar `/login` o `/register`]** → Mitigado por TTL acotado de sesión y cookie `SameSite=Lax`. Documentado en ADR 015 como trade-off aceptado para el tamaño de la plataforma.
- **[SonarCloud detecta code smells preexistentes en `src/frontend/web_app/` al quitar la exclusión]** → Mitigado mediante auditoría previa y refactor puntual en el Bloque 5 antes de tocar `sonar-project.properties`, verificando localmente Ruff, `import-linter`, complejidad y rutas exactas de `coverage-frontend.xml`.
- **[Incompatibilidad de `EVAL` Lua en `fakeredis` sin `lupa`]** → Evitada usando `WATCH / GET / MULTI / DELETE / EXEC`, atómica en Redis real y 100 % soportada por `fakeredis==2.41.0` sin tocar `requirements.lock`, respaldada por un test de integración contra Redis real.

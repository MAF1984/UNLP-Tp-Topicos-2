## ADR 015: Hardening de seguridad, concurrencia multi-worker y panel de administración de ByteTicket Web

**Estado:** Aceptado (alineado con `13-web-v2-admin-hardening`) · **Fecha:** 13/12/2026 · **Etapa:** III (Hardening de seguridad, calidad y operación administrativa en la web)

**Drivers:** Al cierre de la Etapa I (`04-web`), ByteTicket Web dejó cuatro deudas técnicas explícitas para Etapa III: (1) ausencia de protección CSRF en formularios y mutaciones HTMX; (2) un lock en memoria (`threading.Lock`) para la renovación del *access token* que obligaba a correr un único worker de Gunicorn para evitar la doble rotación del *refresh token* (ADR 010); (3) el rol `admin` bloqueado en el inicio de sesión web, sin interfaz para aprobar/rechazar devoluciones (`11-refunds-saga`, ADR 008) ni administrar usuarios; y (4) exclusión total de `src/frontend/**` en SonarCloud y ausencia de cobertura del frontend en CI.

**Contexto:** ByteTicket Web (`src/frontend/web_app/`) es una aplicación SSR sobre Flask 3 + Jinja2 + HTMX que consume únicamente el API Gateway a través del puerto hexagonal `GatewayPort` (validado por `import-linter`), con sesiones en servidor persistidas en Redis (DB 1, prefijo `byteticket:session:`). Las decisiones detalladas y riesgos se encuentran en [`design.md` del change](../../openspec/changes/13-web-v2-admin-hardening/design.md). El rediseño visual y las pantallas de catálogo/sala de espera se tratan por separado en un cambio sucesor para no mezclar decisiones arquitectónicas de seguridad con estética de interfaz.

**Alternativas consideradas:**

- *CSRF con `Flask-WTF` o cookie double-submit*: descartadas. `Flask-WTF` agrega dependencias nuevas y acopla los formularios a clases `WTForm` cuando la web ya usa formularios HTML simples + validación explícita; *double-submit cookie* introduce un segundo estado en cliente teniendo ya sesión de servidor en Redis.
- *Lock distribuido en Redis con script Lua (`EVAL`) o `redis-py` lock + `lupa`*: descartada la dependencia de Lua en test porque `fakeredis==2.41.0` (fijado con hashes en `requirements.lock`) no incluye `lupa`. Usar una transacción optimista Redis (`WATCH / GET / MULTI / DELETE / EXEC`) logra liberación atómica verificando dueño tanto en Redis real como en `fakeredis` sin agregar dependencias.
- *Bandera `CSRF_ENABLED=False` para pruebas heredadas*: descartada; introduce un bypass en código productivo y reduce el valor de las pruebas de integración. Se resuelve mediante un wrapper de cliente en `conftest.py` que inyecta el token real de la sesión en tests heredados, manteniendo la validación real siempre activa.
- *Mantener `src/frontend/**` excluido de SonarCloud*: descartada; impide garantizar el estándar de calidad y cobertura ≥ 80 % en el código productivo de la web.

**Decisión:**

1. **Protección CSRF propia y cabeceras de seguridad (`web_app/csrf.py`, `web_app/observability.py`):**
   - Cada sesión de servidor genera un token criptográficamente seguro (`secrets.token_urlsafe(32)`) almacenado en `session["_csrf_token"]`.
   - Un hook `before_request` intercepta **toda** mutación HTTP (`POST`, `PUT`, `PATCH`, `DELETE`) y compara en tiempo constante (`hmac.compare_digest`) el token esperado contra el campo `csrf_token` del formulario o la cabecera `X-CSRF-Token` (propagada automáticamente por HTMX vía `hx-headers`).
   - Ante ausencia o invalidez responde HTTP `403` (`CSRF_INVALID`) con `request_id` sin invocar al API Gateway.
   - El token CSRF se rota explícitamente en login exitoso y en logout.
   - No existe bandera de desactivación de CSRF en código productivo.
   - Todas las respuestas web incluyen `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY` y `Content-Security-Policy: frame-ancestors 'none'`.
   - *Trade-off aceptado:* las vistas públicas con formularios anónimos (`/login`, `/register`) crean una sesión ligera en Redis DB 1 para almacenar el token CSRF hasta el envío del formulario, acotada por `PERMANENT_SESSION_LIFETIME` y protegida por cookies `HttpOnly` y `SameSite=Lax`.
2. **Lock distribuido en Redis y Gunicorn multi-worker (`web_app/session_store.py`, `src/frontend/Dockerfile`):**
   - Se reemplaza el lock en memoria por una clave Redis `byteticket:session:tokens:lock:<sid>` adquirida con `SET key owner NX EX lock_ttl_s`.
   - El TTL del lock es estrictamente mayor que `GATEWAY_TIMEOUT_S` (`max(15, ceil(GATEWAY_TIMEOUT_S) + 5)` segundos) para impedir que expire mientras un `POST /auth/refresh` lento sigue en vuelo.
   - Dentro del lock se relee la sesión (doble chequeo); si otro worker ya renovó el token, se reutiliza sin rotar nuevamente el *refresh token*.
   - La liberación verifica atómicamente la propiedad del dueño mediante `WATCH / GET / MULTI / DELETE / EXEC` (si el valor cambió por expiración y re-adquisición ajena, aborta sin borrar).
   - Si un worker agota `lock_wait_s` sin obtener el lock, responde HTTP `503` con `request_id` y nunca llama a `POST /auth/refresh` sin poseer el lock.
   - `src/frontend/Dockerfile` eleva el runtime por defecto de 1 a 2 workers Gunicorn (`WEB_WORKERS:-2`).
3. **Rol `admin` y Panel de Administración (`/admin`):**
   - El login web habilita el rol `admin` (redirigiendo a `/admin` y mostrando "Administrador" / enlace "Administración" en la barra superior), manteniendo el registro público restringido a `client` y `event_owner`.
   - El blueprint `/admin` (`@role_required("admin")`) consume exclusivamente el API Gateway a través de `GatewayPort` para: (a) listar devoluciones paginadas con filtro de estado (`GET /refunds`), aprobar (`POST /refunds/{id}/approve`) y rechazar con motivo obligatorio (`POST /refunds/{id}/reject`), manejando `409 REFUND_INVALID_STATE` y enlazando cada fila para precargar el `user_id` en el formulario de usuarios; y (b) actualizar rol (`PATCH /admin/users/{id}/role`) y estado activo (`PATCH /admin/users/{id}/status` con `{"is_active": bool}`), traduciendo `404 USER_NOT_FOUND` y `409 LAST_ADMIN_PROTECTED` a mensajes claros en español.
4. **Calidad y cobertura de `src/frontend/web_app` en SonarCloud y CI:**
   - Se retira `src/frontend/**` de `sonar.exclusions` en `sonar-project.properties`, acotando `sonar.sources` a `src/frontend/web_app` y excluyendo únicamente `src/frontend/tests/**` y `src/frontend/scripts/**`.
   - `.github/workflows/pr-pipeline.yml` ejecuta `pytest` del frontend desde la raíz del repositorio generando `coverage-frontend.xml` con rutas relativas a la raíz (`src/frontend/web_app/...`), lo sube junto con `coverage.xml` y se registra en `sonar.python.coverage.reportPaths`.

**Implicancias:**

- Positivas: protección uniforme frente a CSRF y *clickjacking* sin nuevas dependencias; escalado horizontal/multi-worker seguro sin revocaciones accidentales de familia de tokens; operación completa de devoluciones y usuarios desde navegador; calidad y cobertura del frontend controladas en el Quality Gate de SonarCloud.
- Negativas / riesgos: los formularios anónimos crean claves temporales en Redis DB 1 (acotadas por TTL); ante contención extrema en el refresh de una misma sesión un request puede recibir `503` antes que arriesgar doble rotación; la ausencia de un endpoint `GET /admin/users` en Identity exige operar usuarios por UUID (mitigado con atajos desde la tabla de devoluciones).

**Criterio de verificación:** (1) toda mutación `POST`/`PUT`/`PATCH`/`DELETE` sin token CSRF válido responde `403 CSRF_INVALID` sin invocar al Gateway y el token rota en login/logout; (2) dos instancias independientes de `TokenManager` contra Redis real (y `fakeredis`) generan una sola llamada a `POST /auth/refresh`, la liberación no borra locks ajenos y un lock retenido deriva en HTTP `503`; (3) el contenedor `web` arranca con ≥ 2 workers Gunicorn; (4) un `admin` autenticado opera devoluciones y usuarios en `/admin` y un `client`/`event_owner` recibe `403`; (5) `coverage-frontend.xml` mapea `src/frontend/web_app/...` con cobertura ≥ 85 % y el Quality Gate de SonarCloud aprueba con `src/frontend/web_app` incluido.

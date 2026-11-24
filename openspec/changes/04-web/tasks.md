# Tasks — 04-web

## 1. Andamiaje, Docker, calidad y CI

- [ ] 1.1 Crear el paquete `src/frontend/web_app/` (`create_app()`, `config.py`, `ports.py`, `errors.py`, `gateway_client.py`, `session_store.py`, `observability.py`, `blueprints/`, `templates/base.html`) vacío pero importable, y fijar en `src/frontend/requirements.txt` las versiones exactas de Flask 3, Flask-Session, httpx y gunicorn (más pytest en un bloque de pruebas); verificar con `python -c "import web_app"` dentro del contenedor.
- [ ] 1.2 Escribir primero el test en rojo `src/frontend/tests/test_runtime.py` (arranque con y sin `WEB_SECRET_KEY`, `GET /health` con el Gateway caído, línea JSON de bitácora sin secretos, `Cache-Control: no-store` y `X-Request-ID` en la respuesta); verificar que falla por la ausencia de la implementación.
- [ ] 1.3 Implementar `create_app()` con configuración de entorno (`GATEWAY_URL`, `GATEWAY_TIMEOUT_S`=10, `WEB_SECRET_KEY` obligatoria, `SESSION_COOKIE_SECURE` configurable), `GET /health` y los hooks de `observability.py` (`X-Request-ID` con la regla `^[A-Za-z0-9._-]{1,64}$`, bitácora JSON de una línea por request, `no-store`); verificar que `test_runtime.py` pasa en verde.
- [ ] 1.4 Crear `src/frontend/Dockerfile` (Python 3.12 slim, `curl`, gunicorn `--workers 1 --threads 8`) y agregar el servicio `web` y el volumen `web_sessions` a `docker-compose.yml` (`GATEWAY_URL`, `WEB_SECRET_KEY`, `WEB_PORT` 8080, `depends_on` del Gateway saludable, healthcheck en `/health`, tests montados en `/app/tests`), y las variables en `.env.example`; verificar con `docker compose config` y `docker compose up -d web` mostrando el servicio `healthy`.
- [ ] 1.5 Actualizar `pyproject.toml` (`src/frontend` en `pythonpath`, `web_app` en `known-first-party` de Ruff, `web_app` en el contrato `independence` y un contrato `forbidden` que le impide importar los paquetes del backend), `sonar-project.properties` (`sonar.coverage.exclusions=src/frontend/**` y `src/frontend/tests/**` en `sonar.exclusions`) y `.github/workflows/pr-pipeline.yml` (instalar `src/frontend/requirements.txt` y correr `pytest src/frontend/tests --import-mode=importlib` como paso separado); verificar con `ruff check .`, `lint-imports` y una lectura del YAML del workflow.

## 2. Cliente del Gateway y normalizador de errores

- [ ] 2.1 Escribir primero los tests en rojo `src/frontend/tests/test_errors.py` y `test_gateway_client.py`: los dos formatos de error, `detail` de FastAPI, cuerpo no JSON, `Retry-After`, timeout (504) y error de conexión (503), `X-Request-ID` enviado, `Authorization` presente solo con sesión (también en `GET /events`), sin reintento automático en POST, y `Idempotency-Key` e `If-Match` enviados como header; verificar que fallan.
- [ ] 2.2 Implementar `ports.py` (`GatewayPort`), `errors.py` (`ApiError`, `normalize_error`, catálogo de mensajes en español del diseño) y `gateway_client.py` (`HttpxGatewayClient`, timeout configurable, sin reintentos en mutaciones) y un `FakeGateway` en `src/frontend/tests/fakes.py`; verificar que los tests de 2.1 pasan en verde.
- [ ] 2.3 Escribir y hacer pasar un test que recorra una página de error con el `request_id` visible (`templates/error.html` y manejadores de 403, 404 y 5xx de la web); verificar el escenario "Gateway responde 503" de `web-gateway-client`.

## 3. Sesión y autenticación

- [ ] 3.1 Escribir primero los tests en rojo `src/frontend/tests/test_auth.py` con `FakeGateway`: registro (201, 409, 422 con email conservado), login (200, 401, 429 con `Retry-After`), cookie `HttpOnly` y `SameSite=Lax`, ausencia de tokens en el HTML y en las cabeceras, logout con Gateway disponible y caído, `next` solo hacia rutas internas, redirección al login sin sesión, 403 de un cliente en el panel de owner y login de `admin` rechazado sin sesión; verificar que fallan.
- [ ] 3.2 Escribir primero el test en rojo `src/frontend/tests/test_token_refresh.py`: dos hilos con el token por vencer producen una sola llamada a `POST /auth/refresh`; el segundo hilo usa el token nuevo; un 401 del refresh destruye la sesión y redirige al login.
- [ ] 3.3 Implementar `session_store.py` (acceso tipado a la sesión y `TokenRefresher` con lock por sesión y relectura dentro del lock), `blueprints/auth.py` (registro, login con `GET /auth/me` para el rol, logout) y las plantillas de registro y login (sin rol `admin` en el selector); verificar que los tests de 3.1 y 3.2 pasan en verde.

## 4. Catálogo público

- [ ] 4.1 Escribir primero los tests en rojo `src/frontend/tests/test_browsing.py`: listado con paginación y filtros `category` y `city`, listado vacío, detalle de un evento mixto con precios formateados (`price_cents` a unidades con `Decimal`), 404 del detalle, mapa agrupado por fila y ordenado con etiquetas "A1".."B5", aviso de disponibilidad no garantizada y autoescape de un título con HTML; verificar que fallan.
- [ ] 4.2 Implementar `blueprints/events.py` y las plantillas de listado y detalle (Pico.css y HTMX desde CDN con versión exacta e `integrity` calculado, anotando los hashes verificados en `base.html`); verificar que `test_browsing.py` pasa en verde.

## 5. Flujo de compra del cliente

- [ ] 5.1 Escribir primero los tests en rojo `src/frontend/tests/test_purchase.py`: redirección al login y retorno al evento, selección vacía sin llamada al Gateway, hold exitoso (con guardado de `hold_id`, `version`, `held_until` y etiquetas en la sesión), 409 `SEAT_UNAVAILABLE` y `ZONE_SOLD_OUT` con selección conservada y clave nueva, 422 `LIMIT_EXCEEDED`, `IDEMPOTENCY_IN_PROGRESS` con la misma clave y los segundos de espera, un solo hold activo por sesión, y que un `event_owner` no vea controles de compra; verificar que fallan.
- [ ] 5.2 Escribir primero los tests en rojo de idempotencia y hold: doble envío del formulario con la misma `Idempotency-Key` en `POST /holds` y `POST /orders`, clave inválida o ausente regenerada sin llamar con ella, liberación con `If-Match` (200, `STALE_VERSION`, `HOLD_HAS_ORDER`), hold vencido (`HOLD_EXPIRED`, `HOLD_NOT_FOUND`) que limpia la sesión, y cuenta regresiva basada en `held_until`.
- [ ] 5.3 Escribir primero los tests en rojo del seguimiento del pago: fragmento `PENDING_PAYMENT` con `hx-trigger`, `PAID` con tickets sin trigger, `FAILED` con `failure_reason`, `EXPIRED`, `FAILED_LATE_PAYMENT`, `503 PAYMENTS_UNAVAILABLE` con el hold conservado, tiempo máximo de 60 s con botón "Actualizar", y "Mis tickets" con etiqueta de asiento, de zona y sesión nueva sin órdenes.
- [ ] 5.4 Implementar `blueprints/purchase.py`, la lógica de etiquetas (`seat_id` y `zone_id` a texto legible) y las plantillas de selección, hold, orden (con fragmento HTMX) y "Mis tickets"; verificar que los tests de 5.1, 5.2 y 5.3 pasan en verde.

## 6. Panel básico del owner

- [ ] 6.1 Escribir primero los tests en rojo `src/frontend/tests/test_owner.py`: listado con `GET /events/mine`, 403 para un cliente sin llamar al Gateway, creación (201 y 422 con datos conservados), participantes `nombre:rol`, filas `A:5` convertidas a `rows`, formato de fila inválido rechazado sin llamada, precio a `price_cents` sin `float`, alta de sección general, `SECTION_ALREADY_EXISTS`, publicación (200 y rechazo con mensaje claro) y `Authorization` enviada al ver un borrador propio; verificar que fallan.
- [ ] 6.2 Implementar `blueprints/owner.py` y las plantillas del panel (listado, formulario de evento, formularios de sección, botón publicar); verificar que `test_owner.py` pasa en verde.

## 7. Documentación y verificación integrada

- [ ] 7.1 Escribir `src/frontend/README.md`: cómo levantar la web (`docker compose up -d`), variables, guion de demo paso a paso (owner crea y publica un evento; cliente compra), tabla de `MOCK_GATEWAY_BEHAVIOR` (`success`, `reject`, `timeout`, `late_confirmation`) con lo que muestra la web, límites conocidos (sin ocupación, un proceso, CDN) y enlace al backlog de `design.md`; verificar que cada comando del README se ejecuta tal como está escrito.
- [ ] 7.2 Correr la suite completa y los linters: `ruff check .`, `lint-imports`, `pytest` del backend y `pytest src/frontend/tests --import-mode=importlib` dentro de Docker; verificar que todo queda en verde y que `coverage.xml` del backend no cambia por el frontend.
- [ ] 7.3 Recorrido manual contra el stack real con `docker compose up -d`: registrar un owner, crear un evento con una sección numerada y una general, publicarlo, registrar un cliente, retener asientos y zona, confirmar y ver `PAID` en `success`; repetir con `reject` y `late_confirmation`; comprobar un 409 retomando el mismo asiento desde una segunda sesión, y que ninguna respuesta del navegador contiene un JWT (`curl -i` y herramientas del navegador); anotar el resultado en el PR.
- [ ] 7.4 Verificar la trazabilidad: un `X-Request-ID` generado por la web aparece en la bitácora del Gateway y de Ticketing para una compra (`docker compose logs`); anotar el `request_id` usado en el PR.

## Workflow follow-up

- Abrir el PR de `E1-feature/04-web` hacia `Development` con las dos aprobaciones y el CI en verde.
- Archivar el change (`openspec archive 04-web`) cuando el equipo apruebe el PR y verificar que las seis capabilities `web-*` quedan en `openspec/specs/`.
- Redactar el ADR del frontend en la Etapa III (decisiones 11 y 13 de `design.md`).

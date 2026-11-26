# Proposal

## Why

La Etapa I dejó Identity, Catalog, Ticketing y Payments funcionando detrás del API Gateway (changes 01 a 03), pero hoy solo se pueden ejercitar con Bruno, `curl` o los E2E. Falta una **demo mínima navegable, llamada ByteTicket**, que muestre de punta a punta lo construido: registro y login, catálogo, hold con vencimiento, orden, resultado del pago mock y gestión básica de eventos por un `event_owner`. No es el frontend final: ese llega en la Etapa III junto con su ADR.

## What Changes

- **Nueva app web ByteTicket (paquete `web_app`, servicio de Compose `web`; Flask 3 + Jinja2 + HTMX) en `src/frontend/`**, separada del backend y actuando como **BFF**: el navegador habla solo con Flask, y Flask habla solo con el API Gateway. El navegador nunca recibe ni envía un JWT.
- **Sesión de servidor** (cookie opaca; datos en el Redis de Compose, con base y prefijo de claves propios) que guarda los tokens, el rol, el hold activo y las órdenes del usuario. El refresh del access token se serializa con un lock por sesión para no disparar dos rotaciones simultáneas (el refresh es de un solo uso, ADR 010).
- **Cliente del Gateway** detrás de un puerto (`GatewayPort`) con: propagación de `X-Request-ID`, timeouts explícitos, `Authorization` solo desde la sesión y un **normalizador único de errores** para los dos formatos vigentes (`{"error": {...}}` de Identity, Catalog y Gateway; `{code, message, request_id}` plano de Ticketing).
- **Flujo cliente completo**: registro, login/logout, listado con filtros y paginación, detalle del evento, selección de asientos numerados y de zonas, hold con cuenta regresiva, confirmación de la orden con `Idempotency-Key` en campo oculto, poll del pago y vista de tickets.
- **Flujo `event_owner` básico**: ver sus eventos, crear un evento, agregar secciones (numeradas con filas y generales) y publicarlo.
- **Alcance acotado por el estado de la Etapa I**: Catalog registra `catalog.event.published.v1` en su outbox, pero **no hay relay ni consumidor hacia Ticketing**; el inventario de Ticketing se alimenta con `seed_catalog.py`. Por lo tanto:
  - el **flujo cliente compra sobre eventos sembrados** en Ticketing; un evento publicado en Catalog que no fue sembrado se ve en el catálogo pero no se puede retener (la web lo informa);
  - el **flujo owner muestra creación, secciones y publicación en Catalog, sin compra**;
  - se agrega un script de demo (`src/frontend/scripts/catalog_to_seed.py`) que arma el mensaje de siembra a partir de un evento publicado leído por el Gateway, para sembrar Ticketing con los mismos identificadores sin tocar el backend.
  - El relay de Catalog a Ticketing queda en el backlog de E2.
- **Fuera de alcance**: rol `admin` (la web informa que no está soportado), editar o cancelar eventos, devoluciones, búsqueda, sala de espera. No se modifica ningún servicio de backend.
- **Degradaciones explícitas por huecos del backend** (se documentan como backlog para E2/E3 en `design.md`): el mapa de asientos y las zonas se muestran sin ocupación y el 409 se traduce a un mensaje claro; "mis tickets" y el hold activo viven en la sesión; las etiquetas de asiento se obtienen cruzando con Catalog.
- **Infraestructura**: `Dockerfile` y servicio `web` en `docker-compose.yml`, variables en `.env.example`, tests en `src/frontend/tests` ejecutados por el CI, contratos `import-linter` de aislamiento y exclusión de `src/frontend/**` del análisis de SonarCloud (`sonar.exclusions`), registrada como **deuda técnica a resolver en E3**; los tests del frontend sí corren en el CI.
- **Sin ADR nuevo** (decisión del equipo: es una demo). Las decisiones quedan en `design.md`; el ADR de la web se redacta en la Etapa III. Esto se aparta de la regla de `openspec/config.yaml` que pide un ADR ante decisiones estructurales, y queda registrado como desvío consciente. Lo mismo vale para la exclusión de Sonar y para compartir la instancia de Redis con otros usos (ADR 004 pide instancias separadas): ambos desvíos y su resolución en E3 están en `design.md`.

## Capabilities

### New Capabilities
- `web-gateway-client`: comunicación de la web con el API Gateway: puerto `GatewayPort`, `X-Request-ID` propagado, timeouts, `Authorization` desde la sesión (también en rutas públicas) y normalización de los dos formatos de error con mensajes en español.
- `web-session-auth`: registro, login y logout; sesión de servidor sin JWT en el navegador; refresh proactivo con lock por sesión; control de acceso por rol en la web (admin no soportado).
- `web-event-browsing`: listado público paginado con filtros, detalle del evento, secciones, mapa de asientos y zonas sin ocupación.
- `web-ticket-purchase`: selección, hold con cuenta regresiva, confirmación de la orden con `Idempotency-Key` estable, poll del pago, resultados por estado de la orden y "mis tickets" desde la sesión.
- `web-owner-events`: panel básico del `event_owner` para crear eventos, agregar secciones y publicar.
- `web-app-runtime`: servicio `web` en Compose, `GET /health`, bitácora JSON por request, `Cache-Control: no-store` en páginas dinámicas y configuración por entorno.

### Modified Capabilities
<!-- Ninguna: no cambia el comportamiento de ningún servicio existente. -->

## Impact

- **Nuevo código**: `src/frontend/web_app/` (app Flask ByteTicket, adaptador del Gateway, blueprints, plantillas), `src/frontend/scripts/catalog_to_seed.py` (herramienta de demo), `src/frontend/Dockerfile`, `src/frontend/tests/`, `src/frontend/README.md`.
- **Código modificado**: `src/frontend/requirements.txt`, `docker-compose.yml` (servicio `web`, dependiente de Redis), `.env.example`, `pyproject.toml` (`pythonpath`, `known-first-party`, contratos `import-linter`), `sonar-project.properties` (`sonar.exclusions`), `.github/workflows/pr-pipeline.yml` (instalar dependencias y correr los tests del frontend).
- **Backend**: sin cambios. Se consume solo lo ya expuesto en `route_table.py`.
- **Dependencias nuevas** (solo frontend): Flask 3, Flask-Session, cliente `redis`, httpx, gunicorn; Pico.css y HTMX desde CDN con versión fija.
- **Documentación**: `src/frontend/README.md` de ByteTicket con el alcance de la demo (qué se puede comprar y por qué), el guion de demo, la siembra de Ticketing y la tabla de `MOCK_GATEWAY_BEHAVIOR`; backlog E2/E3 en `design.md`.

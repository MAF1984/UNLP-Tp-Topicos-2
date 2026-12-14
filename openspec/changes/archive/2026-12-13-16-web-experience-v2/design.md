# Design — `16-web-experience-v2`

## Context

Tras completar `13-web-v2-admin-hardening` (ADR 015), ByteTicket Web (`src/frontend/web_app/`) ya cuenta con CSRF en todas las mutaciones, cabeceras de seguridad, lock distribuido en Redis para Gunicorn multi-worker, panel `/admin` funcional e inclusión en SonarCloud (~95 % de cobertura). Sin embargo, la experiencia visual sigue basada en el Pico CSS mínimo de la Etapa I (`04-web`) y varias capacidades ya existentes en el backend de las Etapas II y III (`GET /events/search`, `GET /events/{id}/availability?include=seats`, `GET /orders`, `/waiting-room/events/{id}/{join,position}`) todavía no están expuestas desde la web. Además, el panel `/admin` obliga a operar con UUIDs crudos porque Identity no expone `GET /admin/users` y la tabla de devoluciones no resuelve títulos de eventos.

Este diseño integra todas esas capacidades manteniendo el stack SSR liviano (**Flask 3 + Jinja2 + HTMX + CSS propio**) y las fronteras hexagonales verificadas por `import-linter` (cero imports del backend desde `web_app`), añadiendo únicamente el endpoint aditivo `GET /admin/users` en Identity + API Gateway.

## Goals / Non-Goals

**Goals:**
- Exponer `GET /admin/users` (paginado, filtro por subcadena de email `q` y `role`, solo `admin`, sin `password_hash`) en Identity, API Gateway y `docs/api/identity.openapi.yaml`.
- Hacer el panel `/admin` amigable: mostrar título del evento y correo electrónico en cada devolución y reemplazar la gestión manual por UUID con una tabla paginada + buscador por correo con acciones directas CSRF.
- Implementar el rediseño visual moderno ByteTicket Web v2 (`static/styles.css`, estética oscura de alto contraste inspirada en `ticketya.app`, cards, badges, mapa de butacas con escenario y soporte móvil) manteniendo accesibilidad WCAG AA (0 issues SonarCloud HTML).
- Conectar búsqueda multicriterio FTS (`GET /events/search`), mapa con disponibilidad real (`GET /events/{id}/availability?include=seats`), `Mis tickets` persistente (`GET /orders`) y sala de espera virtual (`/events/<id>/waiting-room` + toggle `requires_queue` en alta de eventos).
- Mantener la cobertura del frontend ≥ 85 %, 0 issues en SonarCloud y 16/16 contratos de `import-linter`.

**Non-Goals:**
- Códigos QR en entradas digitales (descartados por el equipo).
- Migrar a una SPA JavaScript (React/Vue/Vite).
- Asistente conversacional con agentes (cambio opcional separado).
- Cambios destructivos en contratos OpenAPI existentes (`GET /admin/users` es estrictamente aditivo).

## Decisions

### D1. Listado administrativo de usuarios `GET /admin/users` (Identity + API Gateway)
- **Identity (`identity_app`):**
  - `UserRepositoryPort` agrega `list_users(q: str | None, role: Role | None, page: int, page_size: int) -> tuple[list[User], int]`.
  - Adaptador PostgreSQL (`PostgresUserRepository`) aplica filtro `UserModel.email.ilike(f"%{q}%")` (escapando `%` y `_` para evitar comodines accidentales) y filtro exacto `UserModel.role == role.value` si se informan, ordenando por `created_at DESC, id ASC` con `LIMIT / OFFSET` y conteo total en la misma consulta/transacción.
  - `AdminService.list_users(q, role, page, page_size)` valida `role` (si viene, `ValidationError` → 422), `page >= 1` y `1 <= page_size <= 50`.
  - Ruta `GET /admin/users` en `infrastructure/api/routes/admin.py` protegida con `Depends(require_role(Role.ADMIN))`, devolviendo `UserPageResponse(items=[UserResponse.from_entity(u) ...], total=total, page=page, page_size=page_size)` — nunca incluye `password_hash`.
- **API Gateway (`gateway_app/infrastructure/route_table.py`):**
  - Agrega la ruta `GET /admin/users` con `roles=("admin",)` dirigida al upstream `identity`, antes de rutas parametrizadas `/admin/users/{user_id}/...`.
- **Contrato OpenAPI:**
  - Actualización aditiva de `docs/api/identity.openapi.yaml` documentando `GET /admin/users` y el esquema `UserPageResponse`.

### D2. Panel `/admin` enriquecido con títulos de eventos, emails y tabla de usuarios
- **Devoluciones legibles (`web_app/blueprints/admin.py`):**
  - Deduplica los `event_id` presentes en la página de devoluciones y consulta `get_gateway().get_event(event_id)` (en `try ... except ApiError`, degradando silenciosamente al identificador corto si falla).
  - Resuelve `user_id → email` consultando `get_gateway().list_admin_users(ids=...)` (resolución directa por PK en 1 consulta aunque existan cientos de usuarios, con degradación silenciosa al UUID si el servicio falla).
  - Traduce `kind` (`CUSTOMER_REQUEST` → "Solicitud de cliente", `EVENT_CANCELLED` → "Evento cancelado", `LATE_PAYMENT` → "Pago tardío") y muestra IDs cortos (`#a4e6b460`) con tooltip del UUID completo.
- **Tabla y buscador de usuarios en `/admin`:**
  - `GET /admin` consulta además `list_admin_users(q=user_q, role=user_role, page=user_page, page_size=20)` y renderiza una tabla con `Email`, `Rol`, `Estado` (`Habilitado` / `Deshabilitado`) y formularios CSRF inline por fila para cambiar rol (`POST /admin/users/role`) o alternar estado (`POST /admin/users/status`).
  - El atajo **"Gestionar usuario"** en cada devolución apunta a `/admin?user_q=<email>&user_id=<user_id>#usuarios` (o `?user_id=<user_id>#usuarios` si no hubo email), enfocando y filtrando directamente al usuario.
  - Se conserva un bloque `<details>` colapsable "Gestionar por UUID manualmente" (precargado cuando llega `?user_id=`) para operar cualquier UUID fuera de la página actual y mantener 100 % de compatibilidad con la suite existente.

### D3. Rediseño visual ByteTicket Web v2 (`web_app/static/styles.css`, referencia `ticketya.app`)
- **Arquitectura CSS:** hoja propia servida por Flask (`/static/styles.css`) sobre el reset tipográfico de Pico CSS v2 (`<html lang="es" data-theme="dark">`), sin bundler JS ni dependencias npm:
  - Paleta oscura de alto contraste WCAG AA: fondo `#090d16`, tarjetas `#111827`, bordes `#243047`, acento principal `#6366f1` / gradiente `#6366f1 → #ec4899`, badges semánticos (`#22c55e` libre/confirmado/activo, `#f59e0b` sala de espera/pendiente, `#ef4444` ocupado/rechazado/error).
  - **Navbar fija** (`base.html`) con marca ByteTicket, enlaces por rol, pill con email + badge de rol y botón Salir.
  - **Home (`events.html`)**: *hero* con buscador destacado de catálogo (`search_q`, desplegables `<select>` de categoría y ciudad con opción `"Todas"`, orden y rango de fechas en grilla sin desbordes `minmax(0, ...)`), seguido de un layout de **2 columnas** (`.home-layout`): a la izquierda la **Cartelera en lista de una sola columna ancha** (cards horizontales con botón `Ver entradas` a la derecha) y a la derecha un **recuadro lateral amplio (`<aside>` con scroll natural y fondo diferenciado)** con **Recomendaciones IA** (cajita de consulta, cards con `motivo` y controles de privacidad). En pantallas angostas el recuadro lateral pasa debajo de la cartelera.
  - **Mapa de butacas (`event_detail.html`)**: indicador visual `ESCENARIO`, filas alineadas con chips/butacas interactivas (CSS `:has(input:checked)` o label+checkbox accesible) diferenciando **libre**, **seleccionado** y **ocupado (deshabilitado)** + leyenda; zonas generales con barra/badge de cupo real (`available / capacity`).
  - **Accesibilidad SonarCloud WCAG:** todos los `<table>` llevan `<caption>` y `<th scope="col">`, todos los `<input>` y `<select>` llevan `id` y `<label for="...">`, y las imágenes/íconos decorativos usan `aria-hidden="true"`.
  - **Caché de estáticos (`observability.py`):** solo las rutas dinámicas llevan `Cache-Control: no-store`; `/static/...` puede usar `public, max-age=3600` manteniendo las cabeceras de seguridad (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `CSP`).

### D4. Búsqueda multicriterio FTS (`GET /events/search`) y disponibilidad real (`GET /events/{id}/availability?include=seats`)
- **Búsqueda en Home (`web_app/blueprints/events.py`):**
  - El buscador del catálogo usa `search_q` (texto libre), `category`, `city`, `from`, `to` y `sort` (`relevance` | `date`).
  - Si está presente `search_q`, `from`, `to` o `sort`, llama a `get_gateway().search_events(...)` (`GET /events/search`); de lo contrario llama a `get_gateway().list_events(...)` (`GET /events`), conservando 100 % de compatibilidad con pruebas y enlaces existentes.
  - El campo `?q=` del bloque de recomendaciones semánticas RAG sigue funcionando de forma independiente contra `GET /recommendations`.
- **Disponibilidad real en detalle (`web_app/blueprints/events.py`):**
  - Para eventos con `status == "PUBLISHED"`, `load_layout(event_id)` consulta `get_gateway().get_availability(event_id, include_seats=True)` dentro de un `try ... except ApiError` que degrada silenciosamente a `None` ante `404`/`503` o cualquier error de transporte.
  - Si hay disponibilidad: cada asiento cuyo `id` esté en `unavailable_seat_ids` se marca `unavailable = True` (renderizado con `disabled` y estilo de ocupado); cada sección `GENERAL` expone `available` y acota `max` del input numérico a `min(max_per_order, available)` (mostrando "Agotada" cuando `available == 0`).

### D5. `Mis tickets` persistente (`GET /orders`, sin QR)
- `my_tickets()` en `web_app/blueprints/purchase.py` consulta `get_gateway().list_orders(page=page, page_size=20)` (ordenado por más recientes) y cruza cada orden con:
  1. Los registros locales de `session["orders"]` (si existen en esta sesión) para conservar etiquetas humanas detalladas de asientos/zonas.
  2. La resolución deduplicada de `GET /events/{event_id}` (con degradación silenciosa) para mostrar siempre el título del evento aunque la compra sea de una sesión anterior.
  3. El mapa de devoluciones de `GET /refunds` para mostrar estado de devolución o el formulario CSRF de solicitud cuando `status == "PAID"` y no hay devolución activa.
- No se genera ni renderiza ningún código QR.
- En `FakeGateway`, si un test heredado no configuró `"list_orders"`, sintetiza la respuesta desde las órdenes o devuelve `{"items": [], "total": 0, "page": page, "page_size": page_size}` para evitar regresiones masivas, mientras los tests dedicados validan todos los caminos explícitos.

### D6. Sala de espera virtual en ByteTicket Web (`web_app/blueprints/waiting_room.py`)
- **Almacenamiento seguro en servidor:** `session["admission_tokens"]` es un dict `{event_id: {"token": "...", "expires_at": "..."}}` que vive únicamente en Redis DB 1 (sesión de servidor). Ninguna plantilla ni cabecera devuelve el valor del token al navegador.
- **Endpoints web (`@role_required("client")`):**
  - `GET /events/<event_id>/waiting-room`: llama a `join_waiting_room(event_id)`. Si recibe `409 QUEUE_NOT_REQUIRED`, redirige a `/events/<event_id>`. Si recibe `ADMITTED`, guarda el token en sesión. Renderiza `waiting_room.html` con `_waiting_room_status.html`.
  - `GET /events/<event_id>/waiting-room/status`: endpoint de polling HTMX. Llama a `get_waiting_room_position(event_id)` (ante `404 NOT_IN_QUEUE` re-ingresa con `join_waiting_room`). Si `WAITING`, devuelve `_waiting_room_status.html` con `hx-get` + `hx-trigger="every <poll_after_ms>ms"`; si `ADMITTED`, guarda el token en sesión y renderiza el estado admitido sin `hx-trigger` (detiene polling) con botón al evento.
  - `POST /events/<event_id>/waiting-room/leave`: protegido por CSRF; invoca `leave_waiting_room(event_id)`, elimina `session["admission_tokens"].pop(event_id, None)` y redirige a `/events/<event_id>`.
- **Integración con compra (`purchase.py`) y detalle (`event_detail.html`):**
  - En `event_detail.html`: si `event.requires_queue` es `True` y el `client` no tiene token vigente en sesión para `event.id`, muestra un aviso destacado y el botón **"Entrar a la sala de espera"** hacia `/events/<event_id>/waiting-room`.
  - En `purchase.py` (`create_hold`): extrae el token vigente de `session["admission_tokens"].get(event_id)` y lo envía en `get_gateway().create_hold(payload, key, admission_token=token)`. Si el Gateway responde `403 ADMISSION_REQUIRED`, limpia el token de ese evento, hace `flash` informativo y redirige a `/events/<event_id>/waiting-room`.
- **Alta de eventos (`owner_forms.py`, `owner_event_new.html`):**
  - Checkbox `requires_queue` ("Activar sala de espera virtual para eventos masivos") parseado a booleano y enviado en `POST /events`.

## Risks / Trade-offs

- **[Cambios en `src/backend/identity` y `src/backend/gateway`]** → Se mantienen mínimos, estrictamente aditivos (`GET /admin/users`), validados contra `docs/api/identity.openapi.yaml`, `import-linter` y suite completa de backend/integración PostgreSQL.
- **[N+1 moderado al enriquecer títulos de eventos en `/admin` y `/tickets`]** → Mitigado deduplicando `event_id` únicos dentro de la página (máximo 20 por página, en la práctica pocos eventos distintos) y aprovechando la caché Look-Aside de Catalog (`redis-cache`, ADR 004).
- **[Tests heredados del frontend ante el nuevo `GET /orders`, `GET /events/{id}/availability` y `GET /admin/users`]** → `FakeGateway` provee respuestas por defecto seguras cuando el test heredado no configuró esos métodos nuevos, evitando falsos positivos sin ocultar fallos reales en los nuevos tests dedicados.
- **[SonarCloud sobre `src/frontend/web_app/` (Python + HTML + CSS)]** → Se mantiene complejidad cognitiva ≤ 15, literales como constantes y cumplimiento estricto de WCAG AA en todas las plantillas HTML nuevas o renovadas (`id` + `label for`, `<caption>`, `scope="col"`).

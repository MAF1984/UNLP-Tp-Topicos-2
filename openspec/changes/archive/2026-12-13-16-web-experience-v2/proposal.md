# Proposal

## Why

Con el hardening de seguridad, el lock distribuido multi-worker, el panel `/admin` y la incorporación a SonarCloud ya resueltos en `13-web-v2-admin-hardening` (ADR 015), ByteTicket Web todavía conserva el aspecto mínimo de la demo de Etapa I y deja sin exponer desde el navegador las capacidades centrales construidas en las Etapas II y III: búsqueda multicriterio FTS (`GET /events/search`), mapa visual con disponibilidad real de asientos/zonas (`GET /events/{id}/availability?include=seats`), listado persistente de entradas (`GET /orders`), sala de espera virtual FIFO (`/waiting-room/...`) y un panel `/admin` legible (que hoy muestra UUIDs crudos por falta de `GET /admin/users` y de resolución de títulos de eventos). Este change eleva la experiencia visual y funcional de ByteTicket Web (inspirada en `ticketya.app`) para demostrar el 100 % de la plataforma desde el navegador sin introducir código QR ni migrar a una SPA.

## What Changes

- **Identidad y Gateway — Listado administrativo de usuarios (`GET /admin/users`):**
  - Nuevo endpoint exclusivo para `admin` en **Identity** (`GET /admin/users?q=&role=&page=1&page_size=20`), devolviendo `{items, total, page, page_size}` sin `password_hash`, con búsqueda insensible a mayúsculas por subcadena de email y filtro opcional por rol.
  - Declaración de la ruta en el **API Gateway** (`GET /admin/users`, rol `admin` → upstream `identity`) y actualización aditiva de `docs/api/identity.openapi.yaml`.
- **Panel `/admin` amigable (sin operar con UUIDs crudos):**
  - En la tabla de **devoluciones**, resuelve y muestra el **título del evento** (`GET /events/{event_id}` deduplicado, con enlace al detalle y degradación silenciosa) y el **correo del solicitante** (vía `GET /admin/users`), además de traducir los tipos de devolución al español y acortar visualmente los identificadores con tooltip completo.
  - En **Gestión de usuarios**, incorpora un **buscador por email / filtro por rol** y una **tabla paginada de usuarios** (`email`, rol, estado activo/deshabilitado) con controles directos protegidos por CSRF para cambiar rol y habilitar/deshabilitar, manteniendo compatibles las acciones `POST /admin/users/{role,status}`.
- **Rediseño visual v2 de ByteTicket Web (inspirado en `ticketya.app`):**
  - Hoja de estilos propia (`src/frontend/web_app/static/styles.css`) moderna oscura/vibrante de alto contraste (WCAG AA) sobre Flask 3 + Jinja2 + HTMX: barra superior fija por rol, *hero* con buscador destacado, grilla responsiva de *cards* de eventos con badges (categoría, ciudad, fecha, badge "Sala de espera" si `requires_queue`), detalle con mapa visual de escenario y butacas, flujo de checkout limpio y soporte móvil.
- **Búsqueda multicriterio FTS (`GET /events/search`) y mapa con disponibilidad real (`GET /events/{id}/availability?include=seats`):**
  - La Home `/` conecta la barra de búsqueda y filtros (`q`, `category`, `city`, rango de fechas `from`/`to`, `sort`) a `GET /events/search` cuando hay texto o criterios avanzados (manteniendo `GET /events` y el bloque de recomendaciones semánticas RAG).
  - El detalle de evento consulta `GET /events/{id}/availability?include=seats` para mostrar cada asiento ocupado/retenido como deshabilitado y el cupo disponible real (`available / capacity`) en zonas generales, degradando silenciosamente al layout del catálogo si Ticketing no responde o el evento aún no fue proyectado.
- **`Mis tickets` persistente (`GET /orders`):**
  - Reemplaza la dependencia exclusiva de la lista de órdenes en sesión por la consulta paginada `GET /orders` en Ticketing (sobreviviendo al cierre e inicio de sesión), complementando con etiquetas de sesión y resolución del título del evento cuando estén disponibles, manteniendo el flujo de solicitud/estado de devoluciones y **sin códigos QR**.
- **Sala de espera virtual en ByteTicket Web (`/events/<event_id>/waiting-room`):**
  - El organizador puede activar `requires_queue` desde el formulario de alta de evento (`/owner/events/new`).
  - Los clientes que acceden a un evento con `requires_queue = true` (o que reciben `403 ADMISSION_REQUIRED` al retener) ingresan a `/events/<event_id>/waiting-room`, que llama a `POST /waiting-room/events/{id}/join`, hace polling HTMX periódico a `GET /waiting-room/events/{id}/position` respetando `poll_after_ms`, guarda `admission_token` **únicamente en la sesión de servidor** (nunca en HTML/JS) y permite salir de la cola (`DELETE .../position`).
  - Al retener entradas (`POST /holds`), la web envía automáticamente `X-Admission-Token` si la sesión tiene un token vigente para ese evento.

### Fuera de alcance
- Generación de códigos QR en entradas digitales (descartada por el equipo).
- Migración a SPA JavaScript (React/Vue/Vite): se mantiene SSR con Flask 3 + Jinja2 + HTMX + CSS propio.
- Asistente conversacional con agentes (opcional separado).

## Capabilities

### New Capabilities
- `web-waiting-room`: flujo de sala de espera virtual en ByteTicket Web con polling HTMX, resguardo del `admission_token` en sesión de servidor, salida de cola, manejo de `503 QUEUE_UNAVAILABLE` y propagación automática en `X-Admission-Token`.

### Modified Capabilities
- `identity-auth`: incorpora el listado paginado y búsqueda de usuarios `GET /admin/users` (exclusivo `admin`, sin `password_hash`).
- `gateway-rbac`: declara la ruta `GET /admin/users` (solo `admin` → upstream `identity`) en la tabla declarativa del API Gateway.
- `web-admin-panel`: enriquece devoluciones con título del evento y email del solicitante y reemplaza la gestión manual por UUID por una tabla paginada con buscador por correo y acciones directas.
- `web-event-browsing`: conecta búsqueda multicriterio FTS (`GET /events/search`), mapa visual con disponibilidad real (`GET /events/{id}/availability?include=seats`) y diseño visual v2 con *cards* y badges.
- `web-owner-events`: agrega la configuración de `requires_queue` en el alta de eventos del organizador.
- `web-ticket-purchase`: migra "Mis tickets" al listado persistente `GET /orders` (sin QR) e integra `X-Admission-Token` y redirección por `403 ADMISSION_REQUIRED` en `POST /holds`.
- `web-gateway-client`: agrega operaciones para `list_admin_users`, `search_events`, `get_availability`, `list_orders`, sala de espera (`join`, `position`, `leave`) y `admission_token` en `create_hold`, más mensajes en español para errores de cola y admisión.

## Impact

- **Backend (cambios acotados y aditivos):**
  - `src/backend/identity/`: método `list_users` en `UserRepositoryPort`, adaptador PostgreSQL, `AdminService`, esquema `UserPageResponse` y ruta `GET /admin/users` + tests unitarios/integración.
  - `src/backend/gateway/`: nueva entrada `GET /admin/users` en `route_table.py` + test RBAC.
  - `docs/api/identity.openapi.yaml`: documentación del endpoint `GET /admin/users` y esquema `UserPageResponse`.
- **Frontend (`src/frontend/`):**
  - Nuevos archivos `web_app/static/styles.css`, `web_app/blueprints/waiting_room.py`, `web_app/templates/waiting_room.html`, `web_app/templates/_waiting_room_status.html`.
  - Actualización de `web_app/__init__.py`, `ports.py`, `gateway_client.py`, `errors.py`, `owner_forms.py`, `blueprints/{events,purchase,owner,admin}.py`, plantillas HTML y suite de tests (`fakes.py`, `test_admin.py`, `test_browsing.py`, `test_purchase.py`, `test_owner.py`, `test_waiting_room_web.py`).
- **Documentación:** actualización de `src/frontend/README.md`, `README.md`, `docs/bitacora.md` y nota en ADR 015 si aplica (sin requerir ADR nuevo salvo decisión estructural nueva).

# Tasks — `16-web-experience-v2`

## 1. Backend aditivo: `GET /admin/users` en Identity, Gateway y OpenAPI (TDD)

- [x] 1.1 Actualizar `docs/api/identity.openapi.yaml` agregando el endpoint `GET /admin/users` (parámetros `q`, `role`, `page`, `page_size`) y el esquema `UserPageResponse`, y validar con `openapi-spec-validator`.
- [x] 1.2 Escribir tests unitarios y de integración en `src/backend/tests/identity/` para `GET /admin/users` (listado paginado, filtro por subcadena de email insensible a mayúsculas, filtro por rol, ausencia de `password_hash`, rechazo 401/403 para no-admin y 422 por parámetros inválidos) y test RBAC en `src/backend/tests/gateway/test_gateway_rbac.py`.
- [x] 1.3 Implementar `list_users` en `UserRepositoryPort`, `PostgresUserRepository`, `AdminService`, `UserPageResponse` y la ruta `GET /admin/users` en `src/backend/identity/`, y declarar `GET /admin/users` (solo `admin` → `identity`) en `src/backend/gateway/gateway_app/infrastructure/route_table.py`.

## 2. Puerto del Gateway y errores en ByteTicket Web (TDD)

- [x] 2.1 Escribir tests en `src/frontend/tests/test_gateway_client.py` y `src/frontend/tests/test_errors.py` verificando `list_admin_users`, `search_events`, `get_availability`, `list_orders`, `join_waiting_room`, `get_waiting_room_position`, `leave_waiting_room`, la cabecera `X-Admission-Token` en `create_hold`, y los mensajes en español para `ADMISSION_REQUIRED`, `QUEUE_UNAVAILABLE`, `NOT_IN_QUEUE`, `QUEUE_NOT_REQUIRED` y `TOO_MANY_REQUESTS`.
- [x] 2.2 Implementar los nuevos métodos en `web_app/ports.py`, `web_app/gateway_client.py`, `src/frontend/tests/fakes.py` (con defaults seguros para tests heredados) y los nuevos mensajes en `web_app/errors.py`.

## 3. Panel `/admin` amigable con emails, títulos de eventos y tabla de usuarios (TDD)

- [x] 3.1 Ampliar `src/frontend/tests/test_admin.py` cubriendo: resolución del título del evento y del correo del solicitante en filas de devolución (con degradación silenciosa si el evento falla), traducción legible del tipo de devolución, tabla paginada de usuarios con búsqueda por correo (`user_q`) y filtro por rol (`user_role`), y acciones directas de cambio de rol / estado desde la tabla.
- [x] 3.2 Actualizar `src/frontend/web_app/blueprints/admin.py` y `src/frontend/web_app/templates/admin.html` para enriquecer devoluciones y mostrar la tabla/buscador de usuarios (manteniendo compatibilidad con `?user_id=` y cumplimiento WCAG AA).

## 4. Búsqueda multicriterio FTS y mapa con disponibilidad real (TDD)

- [x] 4.1 Escribir tests en `src/frontend/tests/test_browsing.py` cubriendo: búsqueda multicriterio (`search_q`, `category`, `city`, `from`, `to`, `sort`) conectada a `GET /events/search`, preservación de filtros y paginación, independencia respecto a recomendaciones RAG (`?q=`), mapa de asientos numerados con asientos de `unavailable_seat_ids` deshabilitados, cupo disponible real (`available / capacity`) en zonas generales y degradación silenciosa cuando `GET /events/{id}/availability` falla o responde 404.
- [x] 4.2 Implementar la búsqueda multicriterio y la integración de disponibilidad real en `src/frontend/web_app/blueprints/events.py` y `templates/{events,event_detail}.html`.

## 5. `Mis tickets` persistente y Sala de Espera Virtual en la web (TDD)

- [x] 5.1 Escribir tests en `src/frontend/tests/test_order_tracking.py` / `test_purchase.py` verificando que `/tickets` consulta `GET /orders` y muestra compras de sesiones previas con título de evento resuelto, tickets y flujo de devoluciones (sin QR), además de estado vacío claro.
- [x] 5.2 Escribir tests en `src/frontend/tests/test_waiting_room_web.py` y `src/frontend/tests/test_owner.py` cubriendo: checkbox `requires_queue` en `/owner/events/new`, ingreso a `/events/<id>/waiting-room` (RBAC `client`), polling HTMX `WAITING` con `poll_after_ms`, admisión `ADMITTED` guardando `admission_token` solo en sesión de servidor (nunca en HTML/cabeceras), salida de cola con CSRF, manejo de `409 QUEUE_NOT_REQUIRED` y `503 QUEUE_UNAVAILABLE`, envío automático de `X-Admission-Token` en `POST /holds` y redirección ante `403 ADMISSION_REQUIRED`.
- [x] 5.3 Implementar `Mis tickets` persistente y propagación de `X-Admission-Token` / manejo de `ADMISSION_REQUIRED` en `src/frontend/web_app/blueprints/purchase.py`, el toggle `requires_queue` en `owner_forms.py` / `owner_event_new.html`, y el nuevo blueprint `src/frontend/web_app/blueprints/waiting_room.py` + `templates/{waiting_room,_waiting_room_status}.html` (registrándolo en `web_app/__init__.py`).

## 6. Rediseño visual ByteTicket Web v2 (inspirado en `ticketya.app`)

- [x] 6.1 Crear la hoja de estilos `src/frontend/web_app/static/styles.css` (paleta oscura moderna de alto contraste WCAG AA, navbar fija, *hero* de búsqueda, grilla responsiva de *cards* con badges, mapa visual de escenario + butacas, tablas limpias y soporte móvil) y ajustar `observability.py` para servir `/static/...` sin romper `Cache-Control: no-store` en páginas dinámicas.
- [x] 6.2 Actualizar todas las plantillas (`base.html`, `events.html`, `event_detail.html`, `waiting_room.html`, `_waiting_room_status.html`, `hold.html`, `order.html`, `_order_status.html`, `tickets.html`, `login.html`, `register.html`, `owner_events.html`, `owner_event_new.html`, `owner_event.html`, `admin.html`, `error.html`) adoptando el sistema visual v2 y verificando accesibilidad WCAG AA (`id` + `label for`, `<caption>`, `scope="col"`).
- [x] 6.3 Refinar UX de la Home y `/admin` tras revisión visual: desplegables `<select>` de Categoría y Ciudad con opción `"Todas"`, ajuste de `.search-grid` sin desbordes ni corte de palabras, mover "Recomendados para vos" a un recuadro lateral (`<aside>`) junto a la cartelera y garantizar resolución paginada de correos en devoluciones de `/admin`.

## 7. Auditoría de calidad, verificación integral y documentación

- [x] 7.1 Ejecutar Ruff (incluyendo `C901`, `S`, `B`, `SIM` en `src/frontend/web_app`), `lint-imports` (16/16 contratos), validación de los 6 contratos OpenAPI, suite completa del backend (con PostgreSQL/Redis/RabbitMQ) y suite completa del frontend con cobertura (`>= 85 %`).
- [x] 7.2 Verificar visual y funcionalmente el stack completo en Docker (Home v2 + búsqueda FTS, detalle con disponibilidad real, sala de espera virtual, `Mis tickets` persistente tras relogin y panel `/admin` con emails y títulos de eventos) y actualizar `src/frontend/README.md`, `README.md` y `docs/bitacora.md`.
- [x] 7.3 Corregir todos los hallazgos del Quality Gate de SonarCloud en PR #43 (reemplazar `<a role="button">` por clase `.btn`, usar `<output>` / `aria-live="polite"` en lugar de `role="status"`, respetar `prefers-reduced-motion`, garantizar contraste WCAG AA opaco en badges/pills y reducir complejidad cognitiva/literales duplicados en `purchase.py` y `waiting_room.py`).

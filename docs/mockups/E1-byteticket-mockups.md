# 🖥️ Mockups y Recorrido Visual — ByteTicket (Etapa I)

> **Alcance:** En la **Etapa I**, el requisito de mockups se materializó como un **mockup funcional vivo** (`04-web`, **ByteTicket**) implementado con **Flask 3 + Jinja2 + HTMX + Pico.css** bajo el patrón **BFF** (`src/frontend/`). El navegador interactúa únicamente con ByteTicket (`:8080`) y este consume el API Gateway real (`:8000`) sin exponer JWTs al cliente. El diseño visual definitivo y el ADR de frontend corresponden a la **Etapa III**.

---

## 1. Mapa de Pantallas y Rutas

| Flujo | Ruta Web | Plantilla | Rol | Acción Principal / API detrás |
| :--- | :--- | :--- | :---: | :--- |
| **Catálogo público** | `GET /` | `events.html` | Público / Todos | Lista paginada de eventos publicados (`GET /events`) |
| **Detalle y selección** | `GET /events/<id>` | `event_detail.html` | Público / Cliente | Mapa de asientos numerados y selector de cantidad en zonas generales |
| **Registro / Login** | `GET/POST /register`, `/login`, `POST /logout` | `register.html`, `login.html` | Público | Alta de cuenta (`client` / `event_owner`), sesión en Redis con cookie `HttpOnly` |
| **Reserva temporal (Hold)** | `POST /events/<id>/hold`, `GET /hold` | `hold.html` | Cliente | Retención con cuenta regresiva de 10 min, botón confirmar (`Idempotency-Key`) o liberar |
| **Estado de compra (Saga)** | `GET /orders/<id>`, `GET /orders/<id>/status` | `order.html`, `_order_status.html` | Cliente | Polling HTMX cada 2 s (`PENDING_PAYMENT` → `PAID` / `FAILED` / `EXPIRED`) |
| **Mis tickets** | `GET /tickets` | `tickets.html` | Cliente | Listado de tickets emitidos en la sesión actual |
| **Panel del Organizador** | `GET /owner/events`, `GET/POST /owner/events/new` | `owner_events.html`, `owner_event_new.html` | Organizador | Listado propio por estado (`DRAFT`/`PUBLISHED`/`CANCELLED`) y alta de evento |
| **Gestión de secciones** | `GET /owner/events/<id>`, `POST .../sections`, `POST .../publish` | `owner_event.html` | Organizador | Carga de secciones numeradas/generales y publicación del evento |
| **Errores normalizados** | `403`, `404`, `409`, `503`, `504` | `error.html` | Todos | Mensajes claros al usuario + propagación de `X-Request-ID` |

---

## 2. Wireframes de las Pantallas Clave

### 2.1. Catálogo Público (`GET /`)
```text
+------------------------------------------------------------------------------+
| 🎟️ ByteTicket         [Catálogo]  [Mis tickets]  [Mis eventos]   [Salir]    |
+------------------------------------------------------------------------------+
|  Próximos Eventos                                                            |
|  [ Categoría: Todas v ]  [ Ciudad: ________ ]  [ Filtrar ]                   |
|                                                                              |
|  +-----------------------------------+  +----------------------------------+ |
|  | Festival de Jazz 2026             |  | Conferencia DevOps UNLP          | |
|  | 📅 2026-12-10 21:00 UTC           |  | 📅 2026-12-18 14:00 UTC          | |
|  | 📍 Teatro Argentino, La Plata     |  | 📍 Facultad de Informática       | |
|  | [ Ver entradas -> ]               |  | [ Ver entradas -> ]              | |
|  +-----------------------------------+  +----------------------------------+ |
|                                                        < Anterior | Siguiente>
+------------------------------------------------------------------------------+
```

### 2.2. Detalle de Evento y Selección (`GET /events/<event_id>`)
```text
+------------------------------------------------------------------------------+
| 🎟️ ByteTicket                                               [cliente@demo]  |
+------------------------------------------------------------------------------+
|  Festival de Jazz 2026  (Publicado)                                          |
|  📍 Teatro Argentino · La Plata · 📅 2026-12-10 21:00 UTC                    |
|  Participantes: Banda de Jazz (Músicos)                                      |
|                                                                              |
|  -- Sección Numerada: Platea ($15.000,00) ---------------------------------- |
|  Fila A:  [ ] A1   [x] A2   [x] A3   [ ] A4   [ ] A5                         |
|  Fila B:  [ ] B1   [ ] B2   [ ] B3   [ ] B4   [ ] B5                         |
|                                                                              |
|  -- Zona General: Campo ($5.000,00) ---------------------------------------- |
|  Cantidad de entradas:  [ 2  v ]   (máx. por orden según sección)            |
|                                                                              |
|  (input hidden: idempotency_key=<uuid>)                                      |
|  [ 🔒 Retener entradas (10 min) ]                                            |
|  * Si un asiento ya fue retenido por otro usuario -> 409 mensaje claro       |
+------------------------------------------------------------------------------+
```

### 2.3. Reserva con Timer y Seguimiento de Pago (`GET /hold` → `GET /orders/<id>`)
```text
+--------------------------------------+   +-----------------------------------+
|  ⏳ Reserva Activa                   |   |  🧾 Orden #ord_9f3a...            |
|  Tiempo restante:  09:42             |   |  Evento: Festival de Jazz 2026    |
|                                      |   |                                   |
|  Ítems retenidos:                    |   |  Estado (HTMX polling c/ 2s):     |
|   • Platea, fila A, asiento 2  $15k  |──▶|  [ ⏳ Pago en proceso... ]        |
|   • Platea, fila A, asiento 3  $15k  |   |               │                   |
|   • Campo (x2)                 $10k  |   |               ▼                   |
|  Total: $40.000,00 ARS               |   |  [ ✅ PAID — Tickets emitidos ]   |
|                                      |   |   🎟️ Platea, fila A, asiento 2    |
|  [ ✅ Confirmar compra ] [ Liberar ] |   |   🎟️ Platea, fila A, asiento 3    |
+--------------------------------------+   |   🎟️ Campo (x2)                   |
                                           |   [ Ver en Mis tickets ]          |
                                           +-----------------------------------+
```

### 2.4. Panel del Organizador (`GET /owner/events/<event_id>`)
```text
+------------------------------------------------------------------------------+
| 🎟️ ByteTicket — Panel del Organizador                         [owner@demo]  |
+------------------------------------------------------------------------------+
|  Evento: Festival de Jazz 2026   [ Estado: BORRADOR ]                        |
|                                                                              |
|  Secciones configuradas:                                                     |
|   1. Platea (NUMBERED) — $15.000,00 — Filas A:5, B:5                         |
|   2. Campo  (GENERAL)  —  $5.000,00 — Capacidad: 100                         |
|                                                                              |
|  + Agregar nueva sección --------------------------------------------------+ |
|  | Nombre: [__________]  Tipo: [NUMBERED v]  Precio: [_______]             | |
|  | Filas (ej. A:5, B:5) / Capacidad: [____________]   [ + Agregar ]        | |
|  +-------------------------------------------------------------------------+ |
|                                                                              |
|  [ 🚀 Publicar evento ]  (vuelve inmutable el layout de asientos en Catalog) |
+------------------------------------------------------------------------------+
```

---

## 3. Recorrido Rápido de Demostración en Vivo

1. **Levantar el stack** (`bash scripts/setup.sh` en macOS/Linux o `scripts\setup.bat` en Windows) y abrir <http://localhost:8080>.
2. **Flujo Organizador:** Registrarse como *Organizador de eventos*, crear un evento en `/owner/events/new`, agregar una sección numerada (`Platea`) y una general (`Campo`), y presionar **Publicar evento**.
3. **Puente de inventario (Etapa I):** Sembrar el evento publicado en Ticketing (hasta implementar el relay de Catalog en Etapa II):
   ```bash
   docker compose run --rm -T web python -m scripts.catalog_to_seed <event_id> \
     | docker compose run --rm -T ticketing sh -c 'cat > /tmp/seed.json && python -m scripts.seed_catalog /tmp/seed.json'
   ```
4. **Flujo Cliente (Camino feliz):** Registrarse como *Cliente*, abrir el evento, seleccionar asientos/zona, presionar **Retener entradas** (cuenta regresiva de 10 min) y luego **Confirmar compra** observando el polling HTMX hasta `PAID` y la emisión en `/tickets`.
5. **Prueba de concurrencia (`409 Conflict`):** En una ventana privada con otro cliente, intentar retener un asiento ya retenido; ByteTicket muestra el conflicto sin perder la selección.
6. **Prueba de compensación de Saga:** Reiniciar `payments` con `MOCK_GATEWAY_BEHAVIOR=reject docker compose up -d payments` y repetir la compra para observar el estado `FAILED` y la liberación automática de los asientos.

---

## 4. Diferencias Conocidas respecto al Frontend Final (Etapa III)

- **Disponibilidad en mapa:** En Etapa I el backend no expone ocupación previa; los conflictos se validan transaccionalmente al retener (`409`).
- **Persistencia de historial:** *Mis tickets* y el hold activo viven en la sesión Redis actual (no existe aún endpoint de historial de órdenes por usuario).
- **Roles:** Se cubren `client` y `event_owner`; el tablero `admin` y el diseño visual definitivo (con ADR propio y CSRF explícito) pasan a Etapa III.

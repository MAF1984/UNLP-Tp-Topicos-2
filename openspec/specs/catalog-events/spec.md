# catalog-events Specification

## Purpose

Gestión del ciclo de vida de eventos (`DRAFT` → `PUBLISHED` → `CANCELLED`), control de *ownership*, metadatos de sede y participantes, configuración de sala de espera (`requires_queue`) y reglas de edición/listado en Catalog Service.

## Requirements

### Requirement: Creación y edición de eventos con ownership y restricciones por estado
El servicio Catalog SHALL permitir a `event_owner` o `admin` crear eventos en estado `DRAFT` (con `owner_id = sub`, fechas UTC válidas, `venue` y `participants` embebidos) y editarlos respetando ownership: todos los campos en `DRAFT`, solo campos no críticos (`title`, `description`, `category`, `participants`) en `PUBLISHED`, y ninguna edición en `CANCELLED`.

#### Scenario: Creación exitosa de evento en borrador
- **GIVEN** un usuario autenticado con rol `event_owner` y `sub = "owner-1"`
- **WHEN** envía `POST /events` con título (<= 200 chars), descripción (<= 5000 chars), categoría, `starts_at`/`ends_at` UTC futuros válidos, `venue` (`name`, `address`, `city`) y `participants` (`[{name, role}]`)
- **THEN** Catalog crea el evento en estado `DRAFT` con `owner_id = "owner-1"` y responde HTTP 201

#### Scenario: Edición rechazada por ownership
- **GIVEN** un evento existente cuyo `owner_id` es `"owner-1"`
- **WHEN** otro `event_owner` (`sub = "owner-2"`) envía `PATCH /events/{event_id}`
- **THEN** Catalog rechaza la operación y responde HTTP 403 con `error.code = "FORBIDDEN_OWNERSHIP"`

#### Scenario: Edición restringida en evento publicado y bloqueada en cancelado
- **GIVEN** un evento en estado `PUBLISHED` y otro en estado `CANCELLED`
- **WHEN** el `owner` intenta cambiar `starts_at` o `venue` del evento `PUBLISHED`, o cualquier campo del `CANCELLED`
- **THEN** Catalog responde HTTP 409 `EVENT_PUBLISHED_IMMUTABLE_FIELDS` para el publicado y HTTP 409 `EVENT_CANCELLED` para el cancelado; editar `description` en `PUBLISHED` responde HTTP 200

#### Scenario: Datos inválidos o UUID malformado
- **WHEN** se envía `POST /events` con `ends_at <= starts_at`, `starts_at` en el pasado, más de 20 participantes, o un `event_id` que no es UUID válido en el path
- **THEN** Catalog responde HTTP 422 con `error.code = "VALIDATION_ERROR"` en formato estándar `{"error": {"code", "message", "request_id"}}`

### Requirement: Ciclo de vida, máquina de estados, concurrencia y outbox
El servicio Catalog SHALL gobernar el estado del evento con la máquina `DRAFT -> PUBLISHED`, `DRAFT -> CANCELLED` y `PUBLISHED -> CANCELLED`, serializando mutaciones concurrentes sobre el evento, exigiendo al menos una sección válida y fecha futura para publicar, y registrando atómicamente eventos de dominio en `catalog.outbox` y acciones críticas en `catalog.audit_log`.

#### Scenario: Publicación exitosa con outbox y auditoría
- **GIVEN** un evento en estado `DRAFT` con `starts_at > now()` y al menos una sección válida
- **WHEN** su `owner` o un `admin` invoca `POST /events/{event_id}/publish`
- **THEN** el evento pasa a `PUBLISHED` con `published_at`, persiste `catalog.event.published.v1` en `catalog.outbox` con `title`, `category`, `owner_id`, `participants`, `starts_at`, `status = "PUBLISHED"` y `sections`, y un registro en `catalog.audit_log`, respondiendo HTTP 200

#### Scenario: Publicación rechazada sin inventario o con fecha vencida
- **GIVEN** un evento en estado `DRAFT` sin secciones definidas o con `starts_at <= now()`
- **WHEN** su `owner` invoca `POST /events/{event_id}/publish`
- **THEN** Catalog responde HTTP 422 con `error.code = "EVENT_NOT_PUBLISHABLE"`

#### Scenario: Transiciones inválidas o repetidas
- **GIVEN** un evento en estado `PUBLISHED` o `CANCELLED`
- **WHEN** se invoca `POST /events/{event_id}/publish` sobre `PUBLISHED` o `CANCELLED`, o `POST /events/{event_id}/cancel` sobre `CANCELLED`
- **THEN** Catalog responde HTTP 409 con `error.code = "INVALID_STATE_TRANSITION"`

#### Scenario: Cancelación de evento publicado y auditoría de override admin
- **GIVEN** un evento en estado `PUBLISHED` cuyo `owner_id` es `"owner-1"`
- **WHEN** un `admin` edita su descripción y luego invoca `POST /events/{event_id}/cancel`
- **THEN** ambas acciones quedan registradas en `catalog.audit_log` (con `previous_state`, `new_state`, `actor_id`, `trace_id`), el evento pasa a `CANCELLED`, se persiste `catalog.event.cancelled.v1` en `catalog.outbox` con `title`, `category`, `owner_id`, `participants`, `starts_at` y `status = "CANCELLED"`, y responde HTTP 200

### Requirement: Consulta pública y autenticada de eventos con paginación y visibilidad
El servicio Catalog SHALL exponer `GET /events` paginado y filtrado mostrando solo eventos `PUBLISHED` vigentes (`ends_at >= now()`), `GET /events/{event_id}` con autenticación opcional (mostrando borradores y cancelados solo a `owner` o `admin`), y `GET /events/mine` paginado y filtrable por estado para gestión por rol.

#### Scenario: Listado público filtra borradores, cancelados y eventos finalizados
- **GIVEN** eventos en `DRAFT`, `CANCELLED`, `PUBLISHED` con `ends_at` en el pasado y `PUBLISHED` vigentes
- **WHEN** un cliente anónimo invoca `GET /events?page=1&page_size=20&city=la%20plata`
- **THEN** Catalog responde HTTP 200 únicamente con los eventos `PUBLISHED` vigentes de `"La Plata"`, ordenados por `(starts_at ASC, id ASC)` y con `items`, `total`, `page` y `page_size`

#### Scenario: Detalle con autenticación opcional para borradores
- **GIVEN** un evento en estado `DRAFT` cuyo `owner_id` es `"owner-1"`
- **WHEN** un cliente anónimo o `client` (o con `Authorization` malformado/expirado) invoca `GET /events/{event_id}`
- **THEN** Catalog responde HTTP 404 `EVENT_NOT_FOUND`; cuando invoca `"owner-1"` o un `admin` con JWT válido, responde HTTP 200 con el detalle completo

#### Scenario: Listado de gestión con paginación y filtro por estado
- **GIVEN** eventos en `DRAFT`, `PUBLISHED` y `CANCELLED` de distintos owners
- **WHEN** un `event_owner` invoca `GET /events/mine?status=DRAFT&page=1&page_size=10`
- **THEN** Catalog responde HTTP 200 únicamente con sus eventos en `DRAFT`; si invoca un `admin`, retorna todos los eventos en `DRAFT`

### Requirement: Defensa en profundidad, precedencia de errores y salud en Catalog
El servicio Catalog SHALL validar localmente JWT ES256 vía JWKS en rutas protegidas (ignorando `X-User-*`), tolerar `Authorization` inválido como anónimo en rutas públicas con auth opcional, aplicar precedencia `401 -> 403 rol -> 404 -> 403 ownership -> 409 -> 422`, responder `503 AUTH_UNAVAILABLE` si falla JWKS con caché fría, y exponer `GET /health` sin autenticación.

#### Scenario: Solicitud directa con X-User-* falsificado sin JWT válido
- **WHEN** una solicitud a `POST /events` llega sin `Authorization` válido aunque incluya `X-User-Id` y `X-User-Role: admin`
- **THEN** Catalog ignora `X-User-*` y responde HTTP 401 `UNAUTHENTICATED`

#### Scenario: Caché JWKS fría con Identity caído
- **GIVEN** que Catalog aún no descargó el JWKS e Identity no responde
- **WHEN** se invoca una ruta protegida como `POST /events`
- **THEN** Catalog responde HTTP 503 con `error.code = "AUTH_UNAVAILABLE"`

#### Scenario: Health check interno
- **WHEN** se invoca `GET /health` en Catalog
- **THEN** responde HTTP 200 con `{"status": "ok", "service": "catalog"}`

### Requirement: Payload enriquecido y trazabilidad de los eventos del outbox
Catalog SHALL registrar `catalog.event.published.v1` y `catalog.event.cancelled.v1` con el payload definido en `catalog-event-relay` (incluidos `title`, `category`, `owner_id`, `participants`, `starts_at` y `status`) y SHALL guardar en cada fila de `catalog.outbox` el `trace_id` de la solicitud que la originó.

#### Scenario: Trazabilidad de la solicitud
- **GIVEN** una solicitud `POST /events/{event_id}/publish` con cabecera `traceparent`
- **WHEN** Catalog registra el evento en el outbox
- **THEN** la fila queda con el `trace_id` derivado de esa solicitud

#### Scenario: Solicitud sin cabecera de traza
- **GIVEN** una solicitud sin `traceparent`
- **WHEN** Catalog registra el evento en el outbox
- **THEN** la fila queda con `trace_id` nulo y el relay generará uno al publicar

### Requirement: Notificación de cambios de metadatos de un evento publicado
Cuando el `owner` o un `admin` modifica `title`, `description`, `category`, `participants` o `requires_queue` de un evento `PUBLISHED`, el servicio Catalog SHALL registrar atómicamente `catalog.event.updated.v1` en `catalog.outbox`, con el snapshot vigente del evento y la lista `changed_fields` con los campos que efectivamente cambiaron. Catalog SHALL no registrar este evento para eventos `DRAFT`, ni cuando la edición no cambia ningún valor.

#### Scenario: Cambio de título de un evento publicado
- **GIVEN** un evento `PUBLISHED` titulado "Rock Fest"
- **WHEN** su `owner` invoca `PATCH /events/{event_id}` con `title = "Rock Fest 2027"`
- **THEN** responde HTTP 200 y persiste `catalog.event.updated.v1` en `catalog.outbox` con `title = "Rock Fest 2027"` y `changed_fields = ["title"]`

#### Scenario: Edición de un borrador
- **GIVEN** un evento en estado `DRAFT`
- **WHEN** su `owner` modifica el título
- **THEN** responde HTTP 200 y no se registra ningún evento en `catalog.outbox`

#### Scenario: Edición sin cambios
- **GIVEN** un evento `PUBLISHED` titulado "Rock Fest"
- **WHEN** su `owner` invoca `PATCH /events/{event_id}` con `title = "Rock Fest"`
- **THEN** responde HTTP 200 y no se registra `catalog.event.updated.v1`

#### Scenario: Activación de la cola
- **GIVEN** un evento `PUBLISHED` con `requires_queue = false`
- **WHEN** su `owner` invoca `PATCH /events/{event_id}` con `requires_queue = true`
- **THEN** persiste `catalog.event.updated.v1` con `requires_queue = true` y `changed_fields = ["requires_queue"]`

### Requirement: Flag requires_queue del evento
El evento SHALL tener un campo booleano `requires_queue`, por defecto `false`, que el `owner` o un `admin` pueden definir al crear o editar un evento no cancelado y que SHALL devolverse en las respuestas del evento. Un `client` SHALL recibir HTTP 403 si intenta modificarlo.

#### Scenario: Valor por defecto
- **WHEN** el owner crea un evento sin indicar `requires_queue`
- **THEN** responde HTTP 201 con `requires_queue = false`

#### Scenario: Activar la cola en un evento publicado
- **GIVEN** un evento `PUBLISHED`
- **WHEN** su owner invoca `PATCH /events/{event_id}` con `requires_queue = true`
- **THEN** responde HTTP 200 con `requires_queue = true`

#### Scenario: Evento cancelado
- **GIVEN** un evento `CANCELLED`
- **WHEN** su owner intenta cambiar `requires_queue`
- **THEN** responde con el mismo error de edición de un evento cancelado que ya devuelve Catalog

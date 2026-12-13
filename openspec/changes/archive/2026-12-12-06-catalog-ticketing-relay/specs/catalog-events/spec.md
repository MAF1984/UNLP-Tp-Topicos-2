## MODIFIED Requirements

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

## ADDED Requirements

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
Cuando el `owner` o un `admin` modifica `title`, `description`, `category` o `participants` de un evento `PUBLISHED`, el servicio Catalog SHALL registrar atómicamente `catalog.event.updated.v1` en `catalog.outbox`, con el snapshot vigente del evento y la lista `changed_fields` con los campos que efectivamente cambiaron. Catalog SHALL no registrar este evento para eventos `DRAFT`, ni cuando la edición no cambia ningún valor.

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

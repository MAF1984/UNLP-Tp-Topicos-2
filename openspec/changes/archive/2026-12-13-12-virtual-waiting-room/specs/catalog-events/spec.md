# Spec Delta

## ADDED Requirements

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

## MODIFIED Requirements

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

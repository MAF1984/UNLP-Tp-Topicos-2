# catalog-inventory Specification

## Purpose

Definición y validación de inventario base por evento en Catalog Service, abarcando secciones numeradas (`NUMBERED` por filas hasta 5.000 asientos) y zonas generales (`GENERAL`), precios en centavos y límites por orden.

## Requirements

### Requirement: Definición de secciones numeradas y generales (ADR 011 rev. 2)
El servicio Catalog SHALL permitir a `event_owner` (sobre sus eventos) o `admin` definir secciones `NUMBERED` (generador por filas, máximo 5000 asientos, `capacity` derivada) y `GENERAL` (`capacity >= 1`), con `price_cents >= 0`, `currency` ISO-4217 (default `"ARS"`), nombre único por evento y `max_per_order` entre 1 y `min(capacity, 20)`.

#### Scenario: Evento mixto con sección numerada por filas y zona general
- **GIVEN** un evento en estado `DRAFT`
- **WHEN** el `owner` crea una sección `NUMBERED` ("Platea Baja") con `rows = [{"row_label": "A", "count": 5}, {"row_label": "B", "count": 5}]` y una sección `GENERAL` ("Campo") con `capacity = 500`
- **THEN** Catalog genera 10 asientos para Platea Baja (`capacity = 10`, `max_per_order = 6`) y persiste Campo (`capacity = 500`, `max_per_order = 8`, `currency = "ARS"`), respondiendo HTTP 201 en cada creación

#### Scenario: Nombre de sección duplicado en el mismo evento
- **GIVEN** una sección `"Platea Baja"` ya existente en el evento
- **WHEN** se intenta crear otra sección `"  platea baja  "` en el mismo evento
- **THEN** Catalog responde HTTP 409 con `error.code = "SECTION_ALREADY_EXISTS"`

#### Scenario: Límite de asientos o parámetros inválidos
- **WHEN** se solicita una sección `NUMBERED` que genera más de 5000 asientos, o una sección `GENERAL` con `capacity <= 0`, `max_per_order > capacity` o `rows` informados
- **THEN** Catalog responde HTTP 422 con `error.code = "SEAT_LIMIT_EXCEEDED"` (si excede 5000) o `error.code = "VALIDATION_ERROR"`

### Requirement: Generación, consulta del mapa de asientos y visibilidad en borrador
El servicio Catalog SHALL garantizar unicidad `(section_id, row_label, seat_number)` en secciones `NUMBERED` y exponer `GET /events/{event_id}/sections` y `GET /events/{event_id}/sections/{section_id}/seats` públicamente para eventos `PUBLISHED` (y también para `owner`/`admin` autenticados en eventos `DRAFT` o `CANCELLED`).

#### Scenario: Filas o asientos duplicados en definición numerada
- **GIVEN** un evento en estado `DRAFT`
- **WHEN** se crea una sección `NUMBERED` con filas repetidas que producen el mismo `(row_label, seat_number)`
- **THEN** Catalog rechaza la operación y responde HTTP 409 con `error.code = "DUPLICATE_SEAT"`

#### Scenario: Consulta pública del mapa de asientos y rechazo en zona general
- **GIVEN** un evento `PUBLISHED` con una sección `NUMBERED` de 10 asientos y una sección `GENERAL`
- **WHEN** un cliente anónimo invoca `GET /events/{event_id}/sections/{numbered_id}/seats` y luego `GET /events/{event_id}/sections/{general_id}/seats`
- **THEN** la primera responde HTTP 200 con los 10 asientos ordenados (`id`, `row_label`, `seat_number`, `coord_x`, `coord_y`) y la segunda responde HTTP 422 `SECTION_NOT_NUMBERED`

#### Scenario: Owner consulta secciones de su borrador mientras anónimo recibe 404
- **GIVEN** un evento en estado `DRAFT` con una sección creada
- **WHEN** un anónimo invoca `GET /events/{event_id}/sections` recibe HTTP 404 `EVENT_NOT_FOUND`, pero su `owner` con JWT válido recibe HTTP 200 con la lista de secciones
- **THEN** se preserva la privacidad de borradores sin impedir la gestión del owner

### Requirement: Gestión en borrador, inmutabilidad numerada y ajuste de capacidad general
El servicio Catalog SHALL permitir eliminar secciones (`DELETE /events/{event_id}/sections/{section_id}`) y editar precio/nombre/capacidad en `DRAFT`, congelar toda creación, eliminación o mutación de layout `NUMBERED` tras `PUBLISHED`, permitir únicamente ajustar `capacity >= 1` en secciones `GENERAL` publicadas (registrando auditoría y evento `catalog.section.capacity_changed.v1` en `catalog.outbox`), y bloquear toda mutación en `CANCELLED`.

#### Scenario: Eliminación de sección permitida solo en borrador
- **GIVEN** un evento en estado `DRAFT` con una sección `NUMBERED`
- **WHEN** el `owner` invoca `DELETE /events/{event_id}/sections/{section_id}`
- **THEN** Catalog elimina la sección y sus asientos respondiendo HTTP 204; si el evento ya estaba `PUBLISHED`, responde HTTP 409 `LAYOUT_IMMUTABLE`

#### Scenario: Intento de modificar o agregar sección numerada tras publicación
- **GIVEN** un evento en estado `PUBLISHED` con una sección `NUMBERED`
- **WHEN** el `owner` o `admin` intenta crear una sección o modificar una sección `NUMBERED`
- **THEN** Catalog responde HTTP 409 con `error.code = "LAYOUT_IMMUTABLE"`

#### Scenario: Ajuste de capacidad en zona general publicada con auditoría y outbox
- **GIVEN** un evento en estado `PUBLISHED` con una sección `GENERAL` de `capacity = 500`
- **WHEN** el `owner` envía `PATCH /events/{event_id}/sections/{section_id}` con `capacity = 650`
- **THEN** Catalog actualiza la capacidad, registra en `catalog.audit_log`, persiste `catalog.section.capacity_changed.v1` en `catalog.outbox` y responde HTTP 200

#### Scenario: Mutación rechazada en evento cancelado
- **GIVEN** un evento en estado `CANCELLED`
- **WHEN** el `owner` intenta crear, modificar o eliminar una sección
- **THEN** Catalog responde HTTP 409 con `error.code = "EVENT_CANCELLED"`

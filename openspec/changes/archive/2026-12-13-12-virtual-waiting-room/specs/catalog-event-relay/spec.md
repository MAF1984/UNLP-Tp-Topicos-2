# Spec Delta

## MODIFIED Requirements

### Requirement: Contrato de catalog.event.published.v1
El payload de `catalog.event.published.v1` SHALL incluir `event_id`, `title`, `description`, `category`, `owner_id`, `participants[{name, role}]`, `starts_at` (UTC), `venue_city`, `requires_queue`, `status = "PUBLISHED"`, `published_at` y `sections[]`, donde cada sección lleva `section_id`, `name`, `section_type`, `price_cents`, `currency`, `capacity` y `max_per_order`, y las `NUMBERED` además `seats[{seat_id, row, number}]`.

#### Scenario: Payload de publicación completo
- **GIVEN** un evento con título "Rock Fest", categoría `MUSIC`, dos participantes, `requires_queue = true`, una sección `NUMBERED` de 3 asientos y una `GENERAL` de capacidad 500
- **WHEN** el owner lo publica
- **THEN** el mensaje contiene `title`, `description`, `category`, `owner_id`, `participants` (2 elementos con `name` y `role`), `starts_at`, `venue_city`, `requires_queue = true`, `status = "PUBLISHED"` y `sections` con 2 elementos
- **AND** la sección `NUMBERED` trae exactamente 3 `seats` con `seat_id`, `row` y `number`, y la `GENERAL` no trae `seats`

#### Scenario: Campo requerido faltante
- **GIVEN** un mensaje `catalog.event.published.v1` sin `owner_id`
- **WHEN** se valida contra el esquema de contrato
- **THEN** la validación falla indicando el campo faltante

#### Scenario: Tamaño con el máximo de asientos
- **GIVEN** un evento con 4 secciones `NUMBERED` de 5000 asientos cada una
- **WHEN** se serializa el payload de `catalog.event.published.v1`
- **THEN** su tamaño es menor que 2 MiB y el relay lo publica con confirmación del broker

#### Scenario: Consumidor que no conoce el campo
- **GIVEN** un consumidor anterior a este cambio
- **WHEN** recibe un `published` con `requires_queue`
- **THEN** ignora el campo desconocido y procesa el resto, como exige la evolución aditiva de v1

### Requirement: Contrato de catalog.event.updated.v1 y catalog.section.capacity_changed.v1
El payload de `catalog.event.updated.v1` SHALL incluir `event_id`, `title`, `description`, `category`, `owner_id`, `participants`, `starts_at`, `venue_city`, `requires_queue`, `status` y `changed_fields[]`; el de `catalog.section.capacity_changed.v1` SHALL incluir `event_id`, `section_id`, `previous_capacity` y `new_capacity`.

#### Scenario: Cambio de capacidad
- **GIVEN** una sección `GENERAL` publicada con `capacity = 500`
- **WHEN** el owner la cambia a 650
- **THEN** el mensaje contiene `event_id`, `section_id`, `previous_capacity = 500` y `new_capacity = 650`

#### Scenario: Snapshot con el flag
- **GIVEN** un evento publicado al que el owner le activa `requires_queue`
- **WHEN** se registra `catalog.event.updated.v1`
- **THEN** el payload trae `requires_queue = true` junto con el resto del snapshot
